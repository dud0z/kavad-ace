"""홈의 읽기 전용 결과 목록. 페이지에 표시할 회차만 묶어서 조회한다."""
from collections import defaultdict

from sqlalchemy import and_, case, func, or_, select, union_all
from sqlalchemy.orm import Session, aliased, load_only

from models import AnalysisRun, EpitopePrediction, Job, JobToolVersion, PathogenProfile, Project, ResultBatch, Structure
from services.result_projection import epitope_counts, is_placeholder
from services.job_execution import active_job_clause
from services.runs import project_target_protein


def current_structures(db: Session):
    """Step 3의 성공 결과 포인터 또는 Step 2의 현재 대표구조만 선택한다."""
    prediction_job = aliased(Job)
    pointer = AnalysisRun.parameters_json["latest_prediction_job"].as_string()
    predicted = or_(
        and_(prediction_job.status == "SUCCEEDED",
             prediction_job.result_json["structure_id"].as_integer() == Structure.id),
        and_(pointer.is_(None), Structure.source == "COLABFOLD",
             Structure.id == select(func.max(Structure.id)).where(
                 Structure.run_id == AnalysisRun.id, Structure.source == "COLABFOLD",
             ).correlate(AnalysisRun).scalar_subquery()),
    )
    return db.query(Structure, predicted.label("predicted")).join(
        AnalysisRun, AnalysisRun.id == Structure.run_id,
    ).outerjoin(prediction_job, and_(prediction_job.id == pointer, prediction_job.run_id == AnalysisRun.id)).filter(
        or_(Structure.is_representative.is_(True), predicted),
    )


def results_dashboard(db: Session, *, query: str = "", profile_id: int | None = None,
                      state: str = "all", offset: int = 0, limit: int = 10) -> dict:
    structures = current_structures(db).with_entities(
        Structure.run_id.label("run_id"), Structure.created_at.label("updated_at"),
    )
    md_events = select(Job.run_id, func.coalesce(Job.ended_at, Job.queued_at).label("updated_at")).join(
        AnalysisRun, AnalysisRun.id == Job.run_id,
    ).where(Job.id == AnalysisRun.parameters_json["latest_md_job"].as_string(), Job.status == "SUCCEEDED",
            Job.job_type.in_(("MD_SIMULATION", "EXTERNAL_MD_IMPORT")))
    events = union_all(select(ResultBatch.run_id, ResultBatch.created_at.label("updated_at")).where(
        ResultBatch.is_current.is_(True)), structures.statement, md_events).subquery()
    updated = select(events.c.run_id, func.max(events.c.updated_at).label("updated_at")).group_by(events.c.run_id).subquery()
    ranked = select(AnalysisRun.id.label("run_id"), AnalysisRun.project_id,
                    updated.c.updated_at, func.row_number().over(
                        partition_by=AnalysisRun.project_id,
                        order_by=(updated.c.updated_at.desc(), AnalysisRun.id.desc()),
                    ).label("rank")).join(updated, updated.c.run_id == AnalysisRun.id).subquery()
    chosen = select(ranked).where(ranked.c.rank == 1).subquery()
    latest = select(AnalysisRun.project_id, func.max(AnalysisRun.id).label("run_id")).group_by(AnalysisRun.project_id).subquery()
    presence = select(ResultBatch.run_id, func.count().label("kinds")).where(
        ResultBatch.is_current.is_(True)).group_by(ResultBatch.run_id).subquery()
    selected_run = aliased(AnalysisRun)
    selected_md = aliased(Job)
    result_state = case((presence.c.kinds == 2, "both"), (chosen.c.run_id.is_not(None), "partial"), else_="none")
    listing = db.query(Project, selected_run, PathogenProfile, chosen.c.updated_at,
                       latest.c.run_id.label("latest_run_id"), result_state.label("result_state"), selected_md).join(
        PathogenProfile, PathogenProfile.id == Project.pathogen_profile_id,
    ).outerjoin(chosen, chosen.c.project_id == Project.id).outerjoin(
        selected_run, selected_run.id == chosen.c.run_id,
    ).outerjoin(latest, latest.c.project_id == Project.id).outerjoin(presence, presence.c.run_id == chosen.c.run_id).outerjoin(
        selected_md, and_(selected_md.id == selected_run.parameters_json["latest_md_job"].as_string(),
                          selected_md.run_id == selected_run.id, selected_md.status == "SUCCEEDED",
                          selected_md.job_type.in_(("MD_SIMULATION", "EXTERNAL_MD_IMPORT"))),
    )
    if query.strip():
        escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        pattern = f"%{escaped}%"
        listing = listing.filter(or_(*(column.ilike(pattern, escape="\\") for column in (
            Project.name, Project.owner_name, PathogenProfile.name, PathogenProfile.code,
            selected_run.profile_snapshot_json["name"].as_string(),
            selected_run.profile_snapshot_json["code"].as_string(),
            selected_run.profile_snapshot_json["target_protein"].as_string(),
        ))))
    if profile_id is not None:
        listing = listing.filter(Project.pathogen_profile_id == profile_id)
    if state != "all":
        listing = listing.filter(result_state == state)
    totals = dict(listing.with_entities(result_state, func.count()).group_by(result_state).all())
    total = sum(totals.values())
    offset = min(offset, ((total - 1) // limit) * limit) if total else 0
    page = listing.order_by(chosen.c.updated_at.desc().nullslast(), Project.id.desc()).offset(offset).limit(limit).all()
    run_ids = [run.id for _, run, *_ in page if run]
    project_ids = [project.id for project, *_ in page]
    batches: dict[int, list] = defaultdict(list)
    records: dict[int, list] = defaultdict(list)
    modes: dict[str, set[str]] = defaultdict(set)
    structure_rows: dict[int, list] = defaultdict(list)
    active: dict[int, list] = defaultdict(list)
    if run_ids:
        for batch in db.query(ResultBatch).filter(ResultBatch.run_id.in_(run_ids), ResultBatch.is_current.is_(True)):
            batches[batch.run_id].append(batch)
        for row in db.query(EpitopePrediction).join(ResultBatch, ResultBatch.id == EpitopePrediction.batch_id).filter(
            EpitopePrediction.run_id.in_(run_ids), ResultBatch.is_current.is_(True),
        ).options(load_only(EpitopePrediction.id, EpitopePrediction.run_id, EpitopePrediction.epitope_type,
                            EpitopePrediction.residue_number, EpitopePrediction.is_epitope,
                            EpitopePrediction.metadata_json, EpitopePrediction.method)):
            records[row.run_id].append(row)
        job_ids = [batch.job_id for group in batches.values() for batch in group if batch.job_id]
        if job_ids:
            for job_id, mode in db.query(JobToolVersion.job_id, JobToolVersion.adapter_mode).filter(
                JobToolVersion.job_id.in_(job_ids)).distinct():
                modes[job_id].add(mode)
        for structure, predicted in current_structures(db).filter(Structure.run_id.in_(run_ids)):
            structure_rows[structure.run_id].append((structure, bool(predicted)))
    if project_ids:
        for project_id, run_id, count in db.query(AnalysisRun.project_id, AnalysisRun.id, func.count(Job.id)).join(
            Job, Job.run_id == AnalysisRun.id,
        ).filter(AnalysisRun.project_id.in_(project_ids), active_job_clause()).group_by(
            AnalysisRun.project_id, AnalysisRun.id).order_by(AnalysisRun.id.desc()):
            active[project_id].append({"run_id": run_id, "jobs": count})
    items = []
    for project, run, profile, result_date, latest_run_id, row_state, md_job in page:
        snap = run.profile_snapshot_json if run else {}
        snap = snap or {}
        rows = records[run.id] if run else []
        run_batches = batches[run.id] if run else []
        counts = epitope_counts(rows)
        kinds = {batch.epitope_type for batch in run_batches}
        sources = set()
        md_info = None
        if md_job:
            result = md_job.result_json or {}
            md_info = {"job_id": md_job.id, "result_job_id": md_job.id, "status": md_job.status,
                       **{key: result.get(key) for key in ("duration_ns", "mean_rmsd_angstrom", "final_rmsd_angstrom",
                                                           "mean_rmsf_angstrom", "is_mock", "is_placeholder",
                                                           "summary_artifact_id", "log_csv_artifact_id")}}
            if result.get("is_mock"):
                sources.add("sample")
            if result.get("is_placeholder"):
                sources.add("placeholder")
        for batch in run_batches:
            kind_rows = [row for row in rows if row.epitope_type == batch.epitope_type]
            has_placeholder = any(is_placeholder(row) for row in kind_rows) or (batch.provenance_json or {}).get("is_placeholder")
            if has_placeholder:
                sources.add("placeholder")
            if any("fixture" in (row.method or "").lower() for row in kind_rows) or "mock" in modes[batch.job_id or ""]:
                sources.add("sample")
            elif batch.upload_id is not None:
                sources.add("external")
            elif "real" in modes[batch.job_id or ""]:
                sources.add("computed")
            elif not has_placeholder:
                sources.add("unknown")
        candidates = sorted(structure_rows[run.id], key=lambda pair: (pair[1], pair[0].id), reverse=True) if run else []
        structure_info = None
        if candidates:
            structure, predicted = candidates[0]
            structure_info = {"id": structure.id, "tab": "step3" if predicted else "step2"}
            if structure.is_mock:
                sources.add("sample")
            elif structure.source in ("RCSB", "EXTERNAL_PUBLIC"):
                sources.add("external")
            elif structure.source == "COLABFOLD" and structure.is_mock is False:
                sources.add("computed")
            else:
                sources.add("unknown")
        t_rows = [row for row in rows if row.epitope_type == "T_CELL"]
        only_placeholder = (bool(t_rows) and all(is_placeholder(row) for row in t_rows)) or any(
            batch.epitope_type == "T_CELL" and (batch.provenance_json or {}).get("is_placeholder")
            for batch in run_batches
        )
        items.append({
            "project_id": project.id, "project_name": project.name, "owner_name": project.owner_name,
            "profile_id": profile.id, "profile_name": snap.get("name", profile.name),
            "profile_code": snap.get("code", profile.code), "profile_version": snap.get("version", profile.version),
            "target_protein": snap.get("target_protein") or (
                project_target_protein(project.description) if profile.code == "CUSTOM" else None) or profile.target_protein,
            "run_id": run.id if run else None, "latest_run_id": latest_run_id,
            "run_label": (run.parameters_json or {}).get("label") if run else None,
            "updated_at": result_date, "state": row_state, "structure": structure_info, "md": md_info,
            "bcell_registered": "B_CELL" in kinds, "tcell_registered": "T_CELL" in kinds,
            "bcell_count": counts["bcell_count"] if "B_CELL" in kinds else None,
            "tcell_count": counts["tcell_count"] if "T_CELL" in kinds and not only_placeholder else None,
            "both_count": counts["both_count"] if len(kinds) == 2 and not only_placeholder else None,
            "placeholder_count": counts["placeholder_count"], "sources": sorted(sources),
            "active_runs": active[project.id],
        })
    return {"total": total, "offset": offset, "limit": limit, "items": items,
            "counts": {"with_results": totals.get("both", 0) + totals.get("partial", 0),
                       "both_registered": totals.get("both", 0), "without_results": totals.get("none", 0)}}
