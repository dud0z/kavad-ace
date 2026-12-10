CREATE FUNCTION pg_temp.backup_counts() RETURNS jsonb LANGUAGE plpgsql AS $$
DECLARE entry record; total bigint; result jsonb := '{}'::jsonb;
BEGIN
    FOR entry IN SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename LOOP
        EXECUTE format('SELECT count(*) FROM public.%I', entry.tablename) INTO total;
        result := result || jsonb_build_object(entry.tablename, total);
    END LOOP;
    RETURN result;
END $$;
SELECT pg_temp.backup_counts();
