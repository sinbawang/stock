from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from chanlun.models import BiDirection, Segment
from export_structures_with_boxes import export_segments


def test_export_segments_writes_expected_columns(tmp_path: Path) -> None:
    path = tmp_path / "segments.csv"
    segments = [
        Segment(
            segment_id=0,
            direction=BiDirection.UP,
            start_bi_id=1,
            end_bi_id=3,
            start_ts=datetime(2024, 1, 1, 10, 30),
            end_ts=datetime(2024, 1, 3, 14, 0),
            detected_ts=datetime(2024, 1, 3, 14, 1),
            confirmed_ts=datetime(2024, 1, 3, 14, 5),
            start_price=10.0,
            end_price=12.5,
            high=12.5,
            low=9.8,
            norm_bar_range=(4, 12),
            bi_ids=[1, 2, 3],
            is_confirmed=False,
            theory_candidate_end_bi_id=2,
            theory_candidate_end_ts=datetime(2024, 1, 2, 14, 0),
            theory_candidate_end_price=12.2,
            last_same_extreme=12.5,
            last_reverse_extreme=10.8,
            break_bi_id=4,
            stop_reason="same_direction_not_extending",
            is_reclaimed=False,
            absorbed_segment_ids=[],
        )
    ]

    export_segments(path, segments)

    text = path.read_text(encoding="utf-8-sig")
    assert "segment_id,direction,start_bi_id,end_bi_id,theory_candidate_end_bi_id,start_ts,end_ts,detected_ts,confirmed_ts,theory_candidate_end_ts,start_price,end_price,theory_candidate_end_price,high,low,start_norm_idx,end_norm_idx,bi_ids,last_same_extreme,last_reverse_extreme,break_bi_id,stop_reason,is_reclaimed,absorbed_segment_ids,stop_reason_label,stop_category,stop_outcome_bucket,stop_outcome_label,is_theory_confirmed_stop,is_fallback_confirmed_stop,is_pending_stop,is_confirmed,status,note" in text
    assert "0,up,1,3,2,2024-01-01 10:30,2024-01-03 14:00,2024-01-03 14:01,2024-01-03 14:05,2024-01-02 14:00,10.0,12.5,12.2,12.5,9.8,4,12,\"1,2,3\",12.5,10.8,4,same_direction_not_extending,False,,出现同向笔，但没有继续创新高或新低,pending,pending,pending,False,False,True,False,preprocessing,auto_generated" in text