"""Session simulator (pure Python).

`run_session` is the specification of a session.  The compiled core repeats it
step for step and the tests require identical records from both for the same
seeds.  Python is roughly a thousand times slower, so full runs use the core;
this module is for tests, audits and machines without a C++ compiler.

A session record is 16 integers.  Money is in tenths of a dollar.
"""
from __future__ import annotations

from .engine import Shoe, hole_revealed, play_round
from .observer import Observer
from .rng import STREAM_AUX, STREAM_CONTROL, STREAM_OBSERVER, STREAM_SHOE, session_rng
from .rules import MAX_UNITS, UNIT, SimConfig

FIELDS = (
    "observed",  # rounds observed, including the scored ones
    "scored",  # initial wagers scored
    "net",  # final balance minus starting balance (selected strategy)
    "committed",  # units staked on scored rounds, including splits and doubles
    "max_dd",  # largest peak-to-trough fall of the balance
    "min_bal",  # lowest balance reached
    "natural_wins",  # winning naturals on scored rounds
    "ft_bets",  # scored wagers inside the first `window` observed rounds
    "ft_net",  # net of those wagers
    "ft_committed",  # units staked on them
    "reg_net",  # play-every-round net over the first `window` observed rounds
    "reg_committed",  # units staked by play-every-round
    "ctl_net",  # shuffled control: fresh-deck hands at the selected times
    "flags",
    "unknown_rounds",  # rounds observed while the shoe boundary was unknown
    "ctl_committed",
)
NFIELDS = len(FIELDS)
IDX = {name: i for i, name in enumerate(FIELDS)}

F_INCOMPLETE = 1  # fewer than target_wagers were scored
F_BROKE = 2  # stopped because the balance fell below $1
F_BLOCKED = 4  # a table action was refused on a scored round for lack of funds
F_REG_SHORT = 8  # play-every-round balance could not cover a round's stakes
F_CTL_SHORT = 16  # control balance refused an action or fell below $1
F_SIXFIVE_SHORT = 32  # the derived 6:5 balance could not cover a round's stakes
F_CAPPED = 64  # the observation limit ended the session


def _shuffle(shoe: Shoe, obs: Observer, cfg: SimConfig) -> None:
    shoe.shuffle()
    for _ in range(cfg.burn_cards):
        shoe.draw()  # true shoe advances; the observer never learns the rank
    obs.on_shuffle(cfg.burn_cards if cfg.burn_count_known else 0)


def run_session_with_rngs(
    cfg: SimConfig, shoe_rng, ctl_rng, obs_rng, aux_rng, want_path: bool = False,
    decision_log: list | None = None, shoe=None,
):
    """Run one session.  Returns (record tuple, balance path or None).

    `decision_log`, when given, receives one dict per observed round holding
    exactly what the observer knew when the decision was taken.  `shoe` lets a
    test substitute a scripted shoe for the random one.
    """
    if shoe is None:
        shoe = Shoe(shoe_rng)
    fresh = Shoe(ctl_rng)
    obs = Observer(cfg.estimator, cfg.tc_threshold)
    miss_threshold = cfg.miss_threshold()
    table_seats = (1 if cfg.phantom_seat else 0) + cfg.other_seats

    _shuffle(shoe, obs, cfg)
    if cfg.join_mid_shoe:
        target = aux_rng.below(cfg.cut)
        if table_seats > 0:
            while shoe.used < target:
                play_round(shoe, cfg, [MAX_UNITS] * table_seats)
        obs.mark_unknown()

    start = cfg.start_balance_tenths
    bal = reg = ctl = start
    peak = min_bal = start
    max_dd = 0
    observed = scored = committed = natural_wins = 0
    ft_bets = ft_net = ft_committed = 0
    reg_committed = ctl_committed = 0
    flags = unknown_rounds = 0
    round_in_shoe = 0
    played_prev = False
    path = [] if want_path else None

    while scored < cfg.target_wagers:
        if cfg.max_observed and observed >= cfg.max_observed:
            flags |= F_CAPPED
            break
        if bal < UNIT:
            flags |= F_BROKE
            break
        if shoe.used >= cfg.cut:
            _shuffle(shoe, obs, cfg)
            round_in_shoe = 0
            played_prev = False

        # ---- decision: only the observer's knowledge is consulted ----
        flagged = obs.selects()
        if cfg.no_mid_shoe_entry and round_in_shoe > 0 and not played_prev:
            flagged = False
        if not obs.confirmed:
            unknown_rounds += 1
        if decision_log is not None:
            entry = obs.snapshot()
            entry.update(round=observed + 1, shoe_used=shoe.used, flagged=flagged, balance=bal)
            decision_log.append(entry)

        observed += 1
        in_window = observed <= cfg.window
        ours = cfg.phantom_seat or flagged
        n_seats = (1 if ours else 0) + cfg.other_seats
        round_in_shoe += 1
        played_prev = flagged
        if n_seats == 0:
            continue  # nobody at the table: no cards are dealt, nothing to observe

        caps = [MAX_UNITS] * n_seats
        if ours and flagged:
            caps[0] = min(MAX_UNITS, bal // UNIT)
        rr = play_round(shoe, cfg, caps)

        if ours:
            s = rr.seats[0]
            if in_window and cfg.phantom_seat:
                if reg < s.committed * UNIT:
                    flags |= F_REG_SHORT
                reg += s.net
                reg_committed += s.committed
            if flagged:
                if s.blocked:
                    flags |= F_BLOCKED
                if cfg.natural_payout_tenths == 15 and bal - 3 * natural_wins < s.committed * UNIT:
                    flags |= F_SIXFIVE_SHORT
                bal += s.net
                scored += 1
                committed += s.committed
                natural_wins += 1 if s.natural_win else 0
                if bal > peak:
                    peak = bal
                if peak - bal > max_dd:
                    max_dd = peak - bal
                if bal < min_bal:
                    min_bal = bal
                if in_window:
                    ft_bets += 1
                    ft_net += s.net
                    ft_committed += s.committed
                if path is not None:
                    path.append(bal)
                if cfg.phantom_seat:
                    # Shuffled control: an independent fresh six-deck hand at the same moment.
                    if ctl >= UNIT:
                        fresh.shuffle()
                        ccaps = [MAX_UNITS] * n_seats
                        ccaps[0] = min(MAX_UNITS, ctl // UNIT)
                        cs = play_round(fresh, cfg, ccaps).seats[0]
                        if cs.blocked:
                            flags |= F_CTL_SHORT
                        ctl += cs.net
                        ctl_committed += cs.committed
                    else:
                        flags |= F_CTL_SHORT

        # ---- observation: update knowledge for the *next* decision ----
        reveal = hole_revealed(cfg, rr)
        cards = shoe.cards
        for k in range(rr.start_pos, rr.end_pos):
            missed = miss_threshold > 0 and obs_rng.next32() < miss_threshold
            if k == rr.hole_pos and not reveal:
                obs.unseen()  # a face-down card is visibly on the table
            elif missed:
                if cfg.miss_aware:
                    obs.unseen()
            else:
                obs.see(cards[k])

    if scored < cfg.target_wagers:
        flags |= F_INCOMPLETE
    rec = (
        observed, scored, bal - start, committed, max_dd, min_bal, natural_wins,
        ft_bets, ft_net, ft_committed, reg - start, reg_committed, ctl - start,
        flags, unknown_rounds, ctl_committed,
    )
    return rec, path


def run_session(cfg: SimConfig, master_seed: int, index: int, want_path: bool = False):
    return run_session_with_rngs(
        cfg,
        session_rng(master_seed, index, STREAM_SHOE),
        session_rng(master_seed, index, STREAM_CONTROL),
        session_rng(master_seed, index, STREAM_OBSERVER),
        session_rng(master_seed, index, STREAM_AUX),
        want_path,
    )


def run_sessions(cfg: SimConfig, master_seed: int, n: int, first: int = 0, n_paths: int = 0):
    """Run sessions first..first+n-1.  Returns (list of records, list of balance paths)."""
    cfg.validate()
    recs, paths = [], []
    for i in range(first, first + n):
        rec, path = run_session(cfg, master_seed, i, want_path=(i - first) < n_paths)
        recs.append(rec)
        if path is not None:
            paths.append(path)
    return recs, paths
