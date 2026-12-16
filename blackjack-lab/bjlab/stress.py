"""Phase 3: challenge the reference model's assumptions (brief section 4.2).

One condition is changed at a time, then several are combined.  Every scenario
uses the same master seed, so session k of every scenario starts from the same
random streams; where a change only affects what the observer knows, the table
deals exactly the same cards as the baseline.

The combination scenarios are assumptions chosen to look like ordinary table
conditions.  They are not measurements of any real venue.
"""
from __future__ import annotations

from dataclasses import replace

from .manifest import now_utc
from .rules import REFERENCE, SimConfig
from .runner import run_condition
from .sim import IDX
from .stats import paired_diff

OBSERVATION_LIMIT = 3000  # fixed observation limit for every stress scenario

_BASE = replace(REFERENCE, max_observed=OBSERVATION_LIMIT)
_TYPICAL = replace(
    _BASE, dealer_hits_soft17=True, cut=208, other_seats=3, phantom_seat=False, burn_cards=1,
    hole_visibility="when_played", dealer_plays_when_all_bust=False, miss_ppm=20_000,
)

# key, group, label, what changed, config, table cards identical to baseline?
SCENARIOS: list[tuple[str, str, str, str, SimConfig, bool]] = [
    ("baseline", "baseline", "Reference model",
     "The brief's reference model with the 3,000-round observation limit added.", _BASE, True),
    # ---- one change at a time ------------------------------------------------
    ("shuffle_halfway", "single", "Shuffle halfway",
     "Shuffle once 156 cards (half the shoe) are used instead of 234.", replace(_BASE, cut=156), False),
    ("down_card_hidden", "single", "Down card hidden unless turned",
     "The dealer's down card is seen only when the dealer turns it (dealer natural or dealer plays).",
     replace(_BASE, hole_visibility="when_played"), True),
    ("down_card_never", "single", "Down card never seen",
     "Extreme case: the down card's rank never reaches the observer.", replace(_BASE, hole_visibility="never"), True),
    ("burn_1", "single", "One unknown burn card",
     "One card is discarded unseen after each shuffle.", replace(_BASE, burn_cards=1), False),
    ("burn_8", "single", "Eight unknown burn cards",
     "Eight cards are discarded unseen after each shuffle.", replace(_BASE, burn_cards=8), False),
    ("miss_5pct", "single", "5% of cards unread",
     "Each face-up card is missed with probability 5%; missed cards stay in the unseen pool.",
     replace(_BASE, miss_ppm=50_000), True),
    ("miss_20pct", "single", "20% of cards unread",
     "Each face-up card is missed with probability 20%; missed cards stay in the unseen pool.",
     replace(_BASE, miss_ppm=200_000), True),
    ("miss_20pct_naive", "single", "20% unread, naive estimate",
     "As above, but remaining cards are estimated from cards physically left (overstates the true count).",
     replace(_BASE, miss_ppm=200_000, estimator="naive"), True),
    ("dealer_stops", "single", "Dealer stops when all bust",
     "The dealer does not draw once every player hand has bust.", replace(_BASE, dealer_plays_when_all_bust=False), False),
    ("seats_3", "single", "Three seats (virtual seat kept)",
     "Two more seats always play the same tables; our seat is still dealt every round.", replace(_BASE, other_seats=2), False),
    ("seats_7", "single", "Seven seats (virtual seat kept)",
     "Six more seats always play; our seat is still dealt every round.", replace(_BASE, other_seats=6), False),
    ("real_entry", "single", "Seat dealt only when betting",
     "Two other seats always play; our seat receives cards only on selected rounds, so entering changes the cards.",
     replace(_BASE, other_seats=2, phantom_seat=False), False),
    ("empty_table", "single", "Nobody else plays, no virtual seat",
     "Without the virtual seat and without other players no cards are dealt while we wait.",
     replace(_BASE, phantom_seat=False), False),
    ("no_mid_shoe_entry", "single", "No mid-shoe entry",
     "A seat may only bet if it has bet every round since the shuffle (two other seats play).",
     replace(_BASE, other_seats=2, phantom_seat=False, no_mid_shoe_entry=True), False),
    ("late_join", "single", "Arrive mid-shoe",
     "The observer arrives inside a shoe of unknown history and waits for the next confirmed shuffle.",
     replace(_BASE, join_mid_shoe=True), False),
    ("six_to_five", "single", "Naturals pay 6 to 5",
     "A winning original natural earns $1.20 instead of $1.50.", replace(_BASE, natural_payout_tenths=12), True),
    ("dealer_hits_soft17", "single", "Dealer hits soft 17",
     "The dealer draws on soft 17; the decision tables stay frozen.", replace(_BASE, dealer_hits_soft17=True), False),
    # ---- combinations (assumed, not measured) ---------------------------------
    ("combo_favourable", "combination", "Favourable table",
     "3:2, dealer stands on soft 17, 234-card cut, two other players, seat dealt only when betting, one burn card, "
     "down card seen only when turned, dealer stops when all bust, 2% of cards unread.",
     replace(_BASE, other_seats=2, phantom_seat=False, burn_cards=1, hole_visibility="when_played",
             dealer_plays_when_all_bust=False, miss_ppm=20_000), False),
    ("combo_typical", "combination", "Ordinary table",
     "As favourable, but dealer hits soft 17, shuffle at 208 cards (four of six decks) and three other players.",
     _TYPICAL, False),
    ("combo_half_full", "combination", "Half-shoe cut, full table",
     "Ordinary table with the shuffle at 156 cards and six other players.",
     replace(_TYPICAL, cut=156, other_seats=6), False),
    ("combo_typical_6to5", "combination", "Ordinary table, 6 to 5",
     "Ordinary table with naturals paying 6 to 5.", replace(_TYPICAL, natural_payout_tenths=12), False),
    ("combo_half_full_6to5", "combination", "Half-shoe cut, full table, 6 to 5",
     "Half-shoe cut, six other players, naturals paying 6 to 5.",
     replace(_TYPICAL, cut=156, other_seats=6, natural_payout_tenths=12), False),
    ("combo_typical_nmse", "combination", "Ordinary table, no mid-shoe entry",
     "Ordinary table where a seat cannot start betting in the middle of a shoe.",
     replace(_TYPICAL, no_mid_shoe_entry=True), False),
]


def run_stress(full: bool, seed: int = 20240229, engine: str = "auto", sessions: int | None = None) -> dict:
    n = sessions or (200_000 if full else 4_000)
    mode = "full" if full else "fast"
    scenarios = []
    baseline = None
    for key, group, label, description, cfg, same_cards in SCENARIOS:
        run = run_condition(f"stress_{mode}_{key}", cfg, n, seed, engine=engine)
        recs = run["recs"]
        entry = {
            "key": key, "group": group, "label": label, "description": description,
            "config": cfg.to_dict(), "table_cards_identical_to_baseline": same_cards,
            "manifest": {k: run["manifest"][k] for k in ("engine", "seeds", "data", "elapsed_seconds")},
            "summary": run["summary"],
        }
        if baseline is None:
            baseline = recs
        else:
            # same master seed and session index on both sides: a valid paired comparison
            entry["vs_baseline"] = {
                "net": paired_diff(recs[:, IDX["net"]] / 10.0, baseline[:, IDX["net"]] / 10.0),
                "observed_rounds": paired_diff(recs[:, IDX["observed"]], baseline[:, IDX["observed"]]),
            }
        scenarios.append(entry)
    code = run["manifest"]["code_version"]
    return {"mode": mode, "created_utc": now_utc(), "sessions_per_scenario": n, "seed": seed, "observation_limit": OBSERVATION_LIMIT,
            "code_version": code, "scenarios": scenarios}


def print_stress(res: dict) -> None:
    print(f"\nStress tests: {res['sessions_per_scenario']:,} sessions per scenario, seed {res['seed']}, "
          f"observation limit {res['observation_limit']} rounds")
    head = (f"{'scenario':<36} {'net/session':>11} {'95% CI':>19} {'ahead':>7} {'behind':>7} {'rounds':>7} "
            f"{'wagers':>7} {'per 100 wagers':>14} {'per 100 rounds':>14} {'incompl':>8} {'never bet':>9}")
    last_group = None
    for sc in res["scenarios"]:
        if sc["group"] != last_group:
            print(f"\n[{sc['group']}]\n{head}")
            last_group = sc["group"]
        s = sc["summary"]
        net = s["net"]
        per_w = s["net_per_100_scored_wagers"]["ratio"]
        per_r = s["net_per_100_observed_rounds"]["ratio"]
        print(
            f"{sc['label'][:36]:<36} {net['mean']:>+11.4f} [{net['lo']:>+8.4f},{net['hi']:>+8.4f}] "
            f"{100 * s['ahead']['p']:>6.2f}% {100 * s['behind']['p']:>6.2f}% {s['observed_rounds']['mean']:>7.0f} "
            f"{s['scored_wagers']['mean']:>7.2f} {('%+.3f' % per_w) if per_w is not None else 'n/a':>14} "
            f"{('%+.4f' % per_r) if per_r is not None else 'n/a':>14} "
            f"{100 * s['incomplete']['sessions']['p']:>7.2f}% {100 * s['incomplete']['never_bet']['p']:>8.2f}%"
        )
