BEGIN ISOLATION LEVEL REPEATABLE READ;
SET LOCAL lock_timeout = '10s';
-- 모든 공개 테이블의 쓰기를 잠그고 pg_dump가 같은 스냅샷을 읽게 한다.
DO $$
DECLARE entry record;
BEGIN
    FOR entry IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename LOOP
        EXECUTE format('LOCK TABLE public.%I IN SHARE MODE', entry.tablename);
    END LOOP;
    IF EXISTS (SELECT 1 FROM job WHERE status IN ('QUEUED', 'RUNNING', 'CANCEL_REQUESTED')) THEN
        RAISE EXCEPTION '진행 중인 작업이 있어 백업할 수 없습니다.';
    END IF;
    IF EXISTS (SELECT 1 FROM job_execution WHERE state <> 'EXITED') THEN
        RAISE EXCEPTION '실행 프로세스의 종료가 확인되지 않아 백업할 수 없습니다.';
    END IF;
    -- 전송 세션은 저장 경로가 아직 없거나 원본 체크섬이 확정되지 않았을 수 있다.
    IF EXISTS (
        SELECT 1 FROM upload_file
        WHERE validation_status IS DISTINCT FROM 'DISCARDED'
          AND (coalesce(sha256, '') = ''
               OR validation_report_json->'transfer'->>'state' IN ('RECEIVING', 'SEALED'))
    ) THEN
        RAISE EXCEPTION '완료되지 않은 업로드 전송 세션이 있어 백업할 수 없습니다. 전송·검증을 완료하거나 실패·중단된 업로드를 폐기한 뒤 다시 시도하세요.';
    END IF;
END $$;
CREATE FUNCTION pg_temp.backup_counts() RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE entry record; total bigint; result jsonb := '{}'::jsonb;
BEGIN
    FOR entry IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename LOOP
        EXECUTE format('SELECT count(*) FROM public.%I', entry.tablename) INTO total;
        result := result || jsonb_build_object(entry.tablename, total);
    END LOOP;
    RETURN result;
END $$;
SELECT 'SNAPSHOT:' || pg_export_snapshot();
SELECT 'METADATA:' || jsonb_build_object(
    'table_counts', pg_temp.backup_counts(),
    'postgres_major', current_setting('server_version_num')::integer / 10000,
    'file_references', (SELECT coalesce(jsonb_agg(entry), '[]'::jsonb) FROM (
        SELECT path, sha256 FROM artifact
        UNION ALL SELECT saved_path AS path, sha256 FROM upload_file WHERE validation_status IS DISTINCT FROM 'DISCARDED'
        UNION ALL SELECT artifact_path AS path, null AS sha256 FROM structure WHERE artifact_path IS NOT NULL
    ) entry)
)::text;
