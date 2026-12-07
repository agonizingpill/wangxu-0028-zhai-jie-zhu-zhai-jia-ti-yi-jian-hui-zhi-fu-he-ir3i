"""验证 Turnbull 区间删失估计与议事厅两档期望等待规则。

运行：python -I /workspace/tests/hall_stats_test.py
"""
import sys

sys.path.insert(0, "/workspace/backend")

from domain.hall_stats import (  # noqa: E402
    DomainStatsError,
    expected_wait,
    recommend,
    turnbull,
)


def approx(a, b, tol=1e-9):
    assert abs(a - b) <= tol, f"{a} != {b}"


def test_known_interval_turnbull():
    # 三栋楼：
    #  A: 第3天首达 -> 区间 (2,3]，质量只能落在 3
    #  B: 第5天首达 -> 区间 (3,5]，质量可落在 5
    #  C: 末次（第7天）仍未达标 -> 右删失，质量落在 sentinel 8
    samples = [(2, 3), (3, 5), (7, None)]
    est = turnbull(samples)
    days = [int(d) for d in est["days"]]
    assert days == [3, 5, 8], days
    # 每个网格点恰好被一个样本独占 -> 权重各 1/3。
    for got, want in zip(est["weights"], (1 / 3, 1 / 3, 1 / 3), strict=True):
        approx(got, want)
    approx(float(est["cdf"][-1]), 1.0)


def test_morning_evening_cutoff():
    # 单栋楼在第 4 天首达：区间 (2,4]。
    est = turnbull([(2, 4)])
    # 晚档第4天：cutoff=4，应已达标，概率 1，订晚等待 0。
    p_evening, wait_evening = expected_wait(est, 4, "evening")
    approx(p_evening, 1.0)
    approx(wait_evening, 0.0)
    # 早档第4天：cutoff=3，尚未达标，概率 0，空订罚 10。
    p_morning, wait_morning = expected_wait(est, 4, "morning")
    approx(p_morning, 0.0)
    approx(wait_morning, 10.0)
    # 早档第5天：cutoff=4，已达标，订晚等 0 天。
    p5, wait5 = expected_wait(est, 5, "morning")
    approx(p5, 1.0)
    approx(wait5, 0.0)


def test_censored_buildings_count_as_samples():
    # 四栋楼全部末次未达标但有巡查 -> 没有任何已达标网格点 -> 无法估计。
    try:
        turnbull([(3, None), (5, None)])
    except DomainStatsError:
        pass
    else:
        raise AssertionError("全部右删失时应拒绝估计")

    # 两栋：一栋右删失、一栋第2天达标；右删失楼仍是样本。
    result = recommend([(1, 2), (4, None)])
    assert result["sample_size"] == 2
    # 质量：点 2 拿 1/2，sentinel 5 拿 1/2。
    masses = {row["day"]: row["mass"] for row in result["distribution"]}
    approx(masses[2], 0.5)
    approx(masses[5], 0.5)
    approx(result["tail_mass"], 0.5)
    # 晚档第2天：0.5 概率已达标（等待0），0.5 空订罚10 -> 期望 5。
    day2_evening = next(s for s in result["schedule"] if s["day"] == 2 and s["slot"] == "evening")
    approx(day2_evening["reach_probability"], 0.5)
    approx(day2_evening["expected_wait_days"], 5.0)


def test_recommend_picks_minimum_and_returns_both_slots():
    # 达标天数确定为第 6 天（两栋同区间）。
    samples = [(3, 6), (5, 6)]
    result = recommend(samples, horizon_days=8)
    selected = result["selected"]
    # 最优应是晚档第6天：达标概率1、订晚等待0。
    assert selected == {"day": 6, "slot": "evening",
                        "reach_probability": 1.0, "expected_wait_days": 0.0}, selected
    by_key = {(s["day"], s["slot"]): s for s in result["schedule"]}
    # 接口要给两档：同一天早/晚概率不同（早档口径为 d-1）。
    approx(by_key[(6, "morning")]["reach_probability"], 0.0)
    approx(by_key[(6, "evening")]["reach_probability"], 1.0)
    # 早档第7天 cutoff=6：已达标且等待0天；早档第8天才是订晚等1天。
    approx(by_key[(7, "morning")]["reach_probability"], 1.0)
    approx(by_key[(7, "morning")]["expected_wait_days"], 0.0)
    approx(by_key[(8, "morning")]["expected_wait_days"], 1.0)


def test_mixed_intervals_share_mass():
    # 两栋楼的区间重叠在网格点 4：(2,4] 与 (4,6) 不重叠 -> 点4 / 点6 各 1/2。
    est = turnbull([(2, 4), (4, 6)])
    days = [int(d) for d in est["days"]]
    assert days == [4, 6, 7]
    approx(float(est["weights"][0]), 0.5)
    approx(float(est["weights"][1]), 0.5)
    approx(float(est["weights"][2]), 0.0)


def test_empty_and_all_censored_rejected():
    for bad in ([], [(3, None), (5, None)]):
        try:
            recommend(bad)
        except DomainStatsError:
            continue
        raise AssertionError(f"样本 {bad} 应被拒绝")


def test_single_inspection_day_deterministic():
    # 首巡即达标：区间 (0,1]，全部质量落在第1天。
    result = recommend([(0, 1), (0, 1)])
    head = result["distribution"][0]
    assert head["day"] == 1
    approx(head["mass"], 1.0)
    # 晚档第1天即达标，期望等待0，应被选中。
    assert result["selected"] == {"day": 1, "slot": "evening",
                                  "reach_probability": 1.0, "expected_wait_days": 0.0}


def test_tie_prefers_earlier_slot():
    # 确定第3天达标：晚档第3天等待0，早档第4天也等待0，应取更早的晚档第3天。
    result = recommend([(2, 3), (1, 3)], horizon_days=6)
    assert result["selected"]["day"] == 3
    assert result["selected"]["slot"] == "evening"


def test_probabilities_monotone():
    result = recommend([(2, 4), (3, 6), (6, None)])
    schedule = result["schedule"]
    for earlier, later in zip(schedule, schedule[1:]):
        assert later["reach_probability"] + 1e-12 >= earlier["reach_probability"]
    # 同一晚的早档概率不高于晚档。
    for day in range(1, 7):
        morning = next(s for s in schedule if s["day"] == day and s["slot"] == "morning")
        evening = next(s for s in schedule if s["day"] == day and s["slot"] == "evening")
        assert morning["reach_probability"] <= evening["reach_probability"] + 1e-12


def run():
    tests = [obj for name, obj in sorted(globals().items()) if name.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"\n{len(tests)} tests passed")


if __name__ == "__main__":
    run()
