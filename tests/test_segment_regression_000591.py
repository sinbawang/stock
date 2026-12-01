from datetime import date
from pathlib import Path

import pytest

from tests.real_fixture_support import frozen_csv
from tests.segment_regression_support import assert_landmarks_equal, identify_segments_from_csv


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_DAY_CSV = frozen_csv("000591", "day")


def test_000591_day_segments_do_not_regress_to_oversized_single_leg() -> None:
    segments = identify_segments_from_csv(SAMPLE_DAY_CSV)

    assert segments
    assert len(segments) >= 8

    max_norm_span = max(segment.norm_bar_range[1] - segment.norm_bar_range[0] for segment in segments)
    max_bi_count = max(len(segment.bi_ids) for segment in segments)

    assert max_norm_span < 240
    assert max_bi_count < 25
    assert not any(
        segment.start_bi_id == 6 and segment.end_bi_id == 46
        for segment in segments
    )

    assert any(segment.direction.value == "up" for segment in segments)
    assert any(segment.stop_reason in {"feature_sequence_fractal", "feature_sequence_gap_fractal", "reverse_break"} for segment in segments)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "65课线段分解定理：有重叠的连续三笔形成线段，且其中一笔可破坏前线段；"
        "向上三笔 bi108-110 有重叠（5.66~6.32）且 bi108 破坏向下段，应为两段。"
        "当前 theory 以 67 课特征序列底分型为准，未切分（65/67 口径选择待定）"
    ),
)
def test_000591_day_2026_q2_theory_should_split_at_2026_04_30() -> None:
    """65 课定理与 67 课特征序列口径的冲突样本。

    65 课：线段被破坏的充要条件是被另一个线段破坏；有重叠的连续三笔
    必然形成线段。按此，04-30~05-29 的 up/down/up 三笔（bi108-110）
    有重叠且 bi108 已破坏向下段，应在 04-30 切出两段。

    67 课：向下线段只考察向上特征序列的底分型；bi106 被 bi108 包含，
    标准化后无底分型，故不确认 04-30 转折。

    78 课「这个向下的线段」不直接适用：04-30 之后紧接着只有 bi109
    这一笔向下，尚未构成向下线段。当前 theory 跟随 67 课，故先以
    strict xfail 钉住这个口径冲突，待产品明确采用 65 还是 67 基线。
    """

    theory = identify_segments_from_csv(SAMPLE_DAY_CSV, termination_mode="theory")
    theory_down = next(
        segment
        for segment in theory
        if segment.direction.value == "down"
        and segment.start_ts.date() == date(2026, 3, 11)
    )
    theory_up = next(
        segment
        for segment in theory
        if segment.direction.value == "up"
        and segment.start_ts.date() == date(2026, 4, 30)
    )
    assert theory_down.end_ts.date() == date(2026, 4, 30)
    assert theory_up.end_ts.date() == date(2026, 5, 29)
