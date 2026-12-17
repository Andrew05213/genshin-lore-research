import json
from pathlib import Path

import pytest

from scripts.maintenance.prepare_archive_contracts import raw_column_aliases


def test_73_successor_scope_matches_the_physical_event_and_unresolved_owners():
    root = Path(__file__).resolve().parents[1] / "manifests"
    native = json.loads((root / "native-archive-7.3/successor-scope-v1.json").read_bytes())
    event = json.loads((root / "event-narrative-7.3/component-13-physical-scope-v1.json").read_bytes())
    assert native["snapshot_id"] == event["snapshot_id"]
    reuse, = [spec for spec in native["sources"] if spec.get("reuse")]
    source, = [spec for spec in event["sources"] if spec["path"] == reuse["path"]]
    assert source["row_count"] == reuse["source_row_count"] == 15
    unresolved = {owner["field"] for spec in native["sources"] for owner in spec["text_owners"]
                  if owner["owner_role_status"] == "mapping_unresolved"}
    assert len(unresolved) == native["semantic_owner_mapping_unresolved_fields"] == 10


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
