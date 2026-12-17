from scripts.maintenance.prepare_archive_contracts import raw_column_aliases
import pytest


def test_beyond_partial_comparison_is_explicit_and_preserves_legacy_strictness():
    path = 'ExcelBinOutput/BeyondActivityPreviewDataExcelConfigData.json'
    before = [dict(activityId=i, scheduleId=i, sortPriority=i,
                   activityNameTextMapHash=i, OLD=i * 7 + 3) for i in range(21)]
    after = [dict(activityId=i, scheduleId=i, sortPriority=i,
                  activityNameTextMapHash=i, NEW=i * 7 + 3) for i in range(21)]
    after[-1]['activityId'] = 30
    spec = {'path': path, 'text_fields': ['OLD']}
    with pytest.raises(ValueError, match='tuple changed'):
        raw_column_aliases(before, after, spec)
    assert raw_column_aliases(before, after, spec, allow_partial=True) == {'OLD': 'NEW'}
    after[-2]['activityId'] = 21
    with pytest.raises(ValueError, match='tuple changed'):
        raw_column_aliases(before, after, spec, allow_partial=True)
