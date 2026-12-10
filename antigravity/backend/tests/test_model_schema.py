"""타입 표기 교체 전의 DB 정의와 응답 계약을 보존하는지 확인한다."""
import datetime
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql, sqlite
from sqlalchemy.schema import CreateIndex, CreateTable

from database import Base
from schemas import PathogenProfileCreate, PathogenProfileResponse


def schema_snapshot() -> dict[str, Any]:
    result: dict[str, Any] = {}
    for name, dialect in (("postgresql", postgresql.dialect()), ("sqlite", sqlite.dialect())):
        result[name] = {
            table.name: {
                "ddl": str(CreateTable(table).compile(dialect=dialect)),
                "indexes": sorted(str(CreateIndex(index).compile(dialect=dialect)) for index in table.indexes),
                "defaults": {
                    column.name: getattr(getattr(column.default, "arg", None), "__name__", repr(getattr(column.default, "arg", None))) if column.default is not None else None
                    for column in table.columns
                },
            }
            for table in Base.metadata.sorted_tables
        }
    result["relationships"] = {
        mapper.class_.__name__: {
            relation.key: {"target": relation.mapper.class_.__name__, "uselist": relation.uselist,
                           "cascade": str(relation.cascade), "lazy": relation.lazy}
            for relation in mapper.relationships
        }
        for mapper in Base.registry.mappers
    }
    return result


def test_typed_models_preserve_database_contract():
    expected = json.loads((Path(__file__).parent / "fixtures/model_schema.json").read_text(encoding="utf-8"))
    actual = schema_snapshot()
    assert actual == expected


def test_profile_response_keeps_nullable_rules_without_widening_create_input():
    values = {"name": "메타데이터 검증", "code": "SCHEMA-CHECK", "target_protein": "소프트웨어 자료"}
    response = PathogenProfileResponse(name=values["name"], code=values["code"], target_protein=values["target_protein"],
                                      id=1, created_at=datetime.datetime(2026, 1, 1), structure_rules_json=None)
    assert response.model_dump()["structure_rules_json"] is None
    with pytest.raises(ValidationError):
        PathogenProfileCreate.model_validate({**values, "structure_rules_json": None})
