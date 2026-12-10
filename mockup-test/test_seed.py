"""전용 환경의 경계와 공개 fixture 무결성만 검증한다."""
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("mockup_test_seed", Path(__file__).with_name("seed.py"))
assert spec is not None and spec.loader is not None
seed = importlib.util.module_from_spec(spec)
spec.loader.exec_module(seed)


def mockup_environment():
    return {"KAVAD_MOCKUP_TEST_PROJECT": "kavad-mockup-test", "ADAPTER_MODE": "mock",
            "PGHOST": "postgres", "KAVAD_STORAGE_DIR": "/app/storage"}


@pytest.mark.parametrize("key,value", [("KAVAD_MOCKUP_TEST_PROJECT", "kavad"),
                                      ("ADAPTER_MODE", "real"), ("PGHOST", "remote-host"),
                                      ("KAVAD_STORAGE_DIR", "/other/storage"),
                                      ("DATABASE_URL", "postgresql://other/database")])
def test_reject_other_runtime_before_database_import(key, value):
    environment = mockup_environment()
    environment[key] = value
    with pytest.raises(RuntimeError):
        seed.require_mockup_environment(environment)


def test_explicit_mockup_environment():
    seed.require_mockup_environment(mockup_environment())


def test_public_dataset_metadata_and_checksums():
    manifest, entry, entity, sequence = seed.read_dataset(seed.DATA_DIR)
    assert manifest["license"] == "CC0-1.0"
    assert entry["exptl"][0]["method"] == "X-RAY DIFFRACTION"
    assert entity["rcsb_entity_source_organism"][0]["scientific_name"] == "Homo sapiens"
    assert len(sequence) == 76


def test_changed_original_rejected(tmp_path):
    shutil.copytree(seed.DATA_DIR, tmp_path, dirs_exist_ok=True)
    (tmp_path / "1ubq.pdb").write_bytes(b"changed original")
    with pytest.raises(RuntimeError, match="1ubq.pdb"):
        seed.read_dataset(tmp_path)


def test_manifest_cannot_select_unrelated_files(tmp_path):
    shutil.copytree(seed.DATA_DIR, tmp_path, dirs_exist_ok=True)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    manifest["files"]["../unrelated"] = manifest["files"].pop("1ubq.pdb")
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(RuntimeError, match="구성"):
        seed.read_dataset(tmp_path)


def prediction_module():
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    import seed_predictions
    return seed_predictions


def test_prediction_coordinates_match_public_source_exactly():
    module = prediction_module()
    manifest, predicted, records, mapping = module.read_predictions()
    assert manifest["repository_commit"] == "35d9f2e55f97eaba2a7acefbc394db58fb9670bc"
    assert len(predicted) == len(records) == len(mapping) == 286
    assert mapping[0]["source_residue_number"] == 53 and mapping[0]["target_residue_number"] == 1
    assert {row["chain"] for row in predicted} == {"A"}
    assert [row["plddt"] for row in records] == [row["plddt"] for row in predicted]


def test_modified_public_prediction_rejected(tmp_path):
    module = prediction_module()
    shutil.copytree(module.DIRECTORY, tmp_path, dirs_exist_ok=True)
    (tmp_path / "7lkh_A_discotope3.csv").write_text("changed", encoding="utf-8")
    with pytest.raises(RuntimeError, match="무결성"):
        module.read_predictions(tmp_path)
