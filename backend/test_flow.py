from app.domain.error_suggestions import analyze_run_error, apply_heuristic_fixes
from app.engine.config import PipelineConfig
from app.domain.nl_pipeline_state import normalize_extracted_config, validate_generated_config

current_config = {
    'name': 'test_fs',
    'source': {
        'type': 'filesystem',
        'options': {'bucket_url': 'file:///test', 'file_format': 'csv', 'table_name': 'test'}
    },
    'destination': {
        'type': 'duckdb',
        'dataset_name': 'test_dataset'
    }
}
run_error = "'utf-8' codec can't decode byte 0xe9 in position 103: invalid continuation byte"

suggestions = analyze_run_error(run_error, current_config)
print('Suggestions:', suggestions)

heuristic_base = apply_heuristic_fixes(current_config, suggestions)
print('Heuristic Base:', heuristic_base)

normalized = normalize_extracted_config(heuristic_base)
print('Normalized:', normalized)

try:
    config = validate_generated_config(normalized)
    print('Validated:', config.model_dump(exclude_unset=True))
except Exception as e:
    print('Error:', e)
