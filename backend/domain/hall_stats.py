"""Turnbull (NPMLE) estimate for interval-censored days-to-quorum and hall slot waits.

旧楼巡查只回答"截至巡查当天是否达过标"：
* 首次达标落在两次巡查之间 -> 区间删失 (L, R]；
* 末次巡查仍未达标         -> 右删失 L（达标时刻未知，仅知晚于 L）。

Turnbull 自一致性估计把达标天数 T 的质量放在各个巡查日（网格点）上，
右删失样本留下的尾部质量放在最后一个巡查日之后（sentinel G+1）。
议事厅每天有早 / 晚两档：
* 早档 d 的判定口径是"第 d-1 天结束前达标" -> P(T <= d-1)；
* 晚档 d 的判定口径是"第 d   天结束前达标" -> P(T <= d)。
"""
import numpy as np

EMPTY_PENALTY_DAYS = 10.0
TAIL_DAY_OFFSET = 1


def _intervals(samples):
    """把每栋楼的 (L, R) 观测归一化；R=None 表示右删失。"""
    intervals = []
    for left, right in samples:
        if right is None:
            if left < 1:
                raise ValueError("right-censored buildings need at least one inspection day")
            intervals.append((int(left), None))
        else:
            if not (0 <= left < right):
                raise ValueError("interval-censored buildings need 0 <= L < R")
            intervals.append((int(left), int(right)))
    return intervals


def turnbull(samples, *, tol=1e-10, max_iter=10000):
    """对 (L, R] 区间 / (L, None) 右删失样本做 Turnbull 自一致性估计。

    返回网格点 days（巡查日，可能附带 sentinel）、各点质量 weights 与累计分布 cdf。
    weights 与 cdf 长度等于 days；sentinel 点的 cdf 恒为 1.0（右删失尾部归集于此）。
    """
    intervals = _intervals(samples)
    grid = sorted({right for _, right in intervals if right is not None})
    if not grid:
        raise DomainStatsError("至少要有一栋楼在某次巡查中已达标，才能估计达标天数")
    # sentinel 必须晚于所有观测日（含右删失的末次巡查日），右删失尾部才有处可放。
    latest_observation = max(
        right if right is not None else left for left, right in intervals
    )
    sentinel = max(max(grid) + TAIL_DAY_OFFSET, latest_observation + 1)
    days = np.array(grid + [sentinel], dtype=float)
    points = days[:-1]
    n_mass = days.size

    # delta[i, j] = 1 表示第 i 个样本允许 T 的质量落在网格点 days[j] 上。
    delta = np.zeros((len(intervals), n_mass))
    for i, (left, right) in enumerate(intervals):
        if right is None:
            delta[i, days > left] = 1.0          # 右删失：允许晚于 L 的点（含 sentinel）
        else:
            # 区间 (L, R]：sentinel 大于 R，天然被排除。
            delta[i, (days > left) & (days <= right)] = 1.0

    weights = np.full(n_mass, 1.0 / n_mass)
    for _ in range(max_iter):
        allocated = delta * weights
        denom = allocated.sum(axis=1, keepdims=True)
        contribution = np.divide(
            allocated, denom, out=np.zeros_like(allocated), where=denom != 0,
        )
        # 某样本允许的点当前权重全为 0（如初始为 0 的 sentinel）：
        # 按自一致性约定均匀摊到它允许的所有网格点，避免 0/0。
        for i in np.flatnonzero(denom.ravel() == 0.0):
            allowed = delta[i] > 0
            contribution[i, allowed] = 1.0 / allowed.sum()
        updated = contribution.sum(axis=0) / len(intervals)
        if np.max(np.abs(updated - weights)) < tol:
            weights = updated
            break
        weights = updated

    cdf = np.cumsum(weights)
    cdf[-1] = 1.0
    return {"days": days, "weights": weights, "cdf": cdf,
            "grid_size": int(points.size), "sample_size": len(intervals)}


def _cdf_at(estimate, day):
    """P(T <= day)；day < 首个网格点时为 0。"""
    days, cdf = estimate["days"], estimate["cdf"]
    idx = np.searchsorted(days, day, side="right") - 1
    return 0.0 if idx < 0 else float(cdf[idx])


def expected_wait(estimate, slot_day, slot_kind, *, penalty=EMPTY_PENALTY_DAYS):
    """单档期望等待天数：空订罚 10 天，订晚按达标后实等天数。"""
    cutoff = slot_day - 1 if slot_kind == "morning" else slot_day
    probability = _cdf_at(estimate, cutoff)
    days, weights = estimate["days"], estimate["weights"]

    # 达标晚于档位（空订）：贡献概率 * 10。
    empty = (1.0 - probability) * penalty

    # 达标不晚于档位（订晚）：按各网格点的达标天数加权计算 (cutoff - T)。
    reachable = days <= cutoff
    late = float(np.sum(weights[reachable] * (cutoff - days[reachable])))
    return probability, empty + late


def recommend(samples, *, horizon_days=None, penalty=EMPTY_PENALTY_DAYS):
    """跑完整估计并扫描早/晚两档，挑期望等待最少的一档。"""
    estimate = turnbull(samples)
    sentinel = int(estimate["days"][-1])
    horizon = horizon_days or sentinel

    schedule = []
    best = None
    for day in range(1, horizon + 1):
        for kind in ("morning", "evening"):
            probability, wait = expected_wait(estimate, day, kind, penalty=penalty)
            slot = {"day": day, "slot": kind, "reach_probability": probability,
                    "expected_wait_days": wait}
            schedule.append(slot)
            # 确定性平局规则：期望等待相同时取更早的天、同一天取早档（扫描顺序天然保证）。
            if best is None or wait < best["expected_wait_days"]:
                best = slot

    distribution = [
        {"day": int(estimate["days"][j]), "mass": float(estimate["weights"][j]),
         "cdf": float(estimate["cdf"][j]),
         "tail": j == estimate["days"].size - 1}
        for j in range(estimate["days"].size)
    ]
    return {
        "sample_size": estimate["sample_size"],
        "inspection_days": estimate["grid_size"],
        "empty_penalty_days": penalty,
        "distribution": distribution,
        "tail_mass": float(estimate["weights"][-1]),
        "schedule": schedule,
        "selected": best,
    }


class DomainStatsError(ValueError):
    """样本无法支持估计时抛出，由路由层翻译成 409。"""
