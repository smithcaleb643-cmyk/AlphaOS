// bjcore - compiled simulation core for bjlab (offline blackjack experiment).
//
// This is an independent implementation of the experiment brief.  It mirrors
// bjlab/engine.py, bjlab/observer.py and bjlab/sim.py step for step; the test
// suite requires identical output from both for the same seeds.  It shares no
// code with reference/equal.cpp.
//
// Build (any C++17 compiler, no dependencies):
//   g++  -O2 -std=c++17 -pthread core/bjcore.cpp -o build/bjcore
//   cl   /O2 /std:c++17 /EHsc core\bjcore.cpp /Fe:build\bjcore.exe
//
// Modes:
//   bjcore version
//   bjcore tables                     dump the decision tables
//   bjcore rng <state> <seq> <n>      PCG32 test vector
//   bjcore rounds [cfg key=value...]  play prescribed shoes read from stdin
//   bjcore sim key=value...           run sessions, write 16xint32 records
//   bjcore refstream out=FILE         replay the frozen program's random streams
//
// Money is an integer number of tenths of a dollar.  Cards are 1..10 (1 = ace).

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <random>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

static const char* CORE_VERSION = "bjcore-1.0";

static const int SHOE_SIZE = 312;
static const int MAX_HANDS = 4;
static const int MAX_UNITS = 8;
static const int UNIT = 10;
static const int MAX_SEATS = 7;

// ---------------------------------------------------------------- random ---

static inline uint64_t mix64(uint64_t x) {
    x += 0x9E3779B97F4A7C15ULL;
    x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL;
    x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL;
    return x ^ (x >> 31);
}

// PCG32 by default.  In "mt" mode the generator is std::mt19937, whose output
// sequence is fixed by the C++ standard, combined with the same bounded-integer
// method (Lemire) that libstdc++ >= 11 uses inside uniform_int_distribution.
// That reproduces the frozen program's card streams on any compiler.
struct Rng {
    bool use_mt = false;
    std::mt19937 mt;
    uint64_t state = 0, inc = 1;

    void seed_pcg(uint64_t initstate, uint64_t initseq) {
        use_mt = false;
        state = 0;
        inc = (initseq << 1) | 1ULL;
        next32();
        state += initstate;
        next32();
    }
    void seed_mt(uint32_t seed) {
        use_mt = true;
        mt.seed(seed);
    }
    inline uint32_t next32() {
        if (use_mt) return (uint32_t)mt();
        uint64_t old = state;
        state = old * 6364136223846793005ULL + inc;
        uint32_t xorshifted = (uint32_t)(((old >> 18) ^ old) >> 27);
        uint32_t rot = (uint32_t)(old >> 59);
        return (xorshifted >> rot) | (xorshifted << ((32 - rot) & 31));
    }
    inline uint32_t below(uint32_t n) {  // uniform in [0, n)
        uint64_t m = (uint64_t)next32() * n;
        uint32_t low = (uint32_t)m;
        if (low < n) {
            uint32_t threshold = (uint32_t)(0u - n) % n;
            while (low < threshold) {
                m = (uint64_t)next32() * n;
                low = (uint32_t)m;
            }
        }
        return (uint32_t)(m >> 32);
    }
};

static void session_rng(Rng& r, uint64_t master_seed, uint64_t session_index, uint64_t stream) {
    uint64_t key = mix64(mix64(master_seed) ^ (session_index * 8 + stream));
    r.seed_pcg(key, mix64(key + 1));
}

// ------------------------------------------------------------------ shoe ---

static uint8_t SORTED_SHOE[SHOE_SIZE];

struct Shoe {
    uint8_t cards[SHOE_SIZE];
    int used = 0;
    int limit = SHOE_SIZE;
    bool fixed = false;  // prescribed order (tests); no random numbers consumed
    Rng* rng = nullptr;

    void shuffle() {
        if (fixed) throw std::runtime_error("a fixed shoe cannot be reshuffled");
        std::memcpy(cards, SORTED_SHOE, SHOE_SIZE);
        used = 0;
    }
    inline int draw() {
        int i = used;
        if (i >= limit) throw std::runtime_error("shoe ran out of cards inside a round");
        if (!fixed) {
            int j = i + (int)rng->below((uint32_t)(SHOE_SIZE - i));
            uint8_t t = cards[i];
            cards[i] = cards[j];
            cards[j] = t;
        }
        used = i + 1;
        return cards[i];
    }
};

// --------------------------------------------------------------- strategy ---
// Tables transcribed from section 2 of the brief.  Index [holding][dealer up],
// dealer up card 1 = ace ... 10 = ten-value.

static bool T_SPLIT[11][11];
static bool T_DBL_HARD[22][11];
static bool T_DBL_SOFT[22][11];

static void mark(bool* row, int lo, int hi) {
    for (int u = lo; u <= hi; ++u) row[u] = true;
}

static void init_tables() {
    for (int j = 0; j < SHOE_SIZE; ++j) SORTED_SHOE[j] = (uint8_t)std::min(10, 1 + j / 24);
    std::memset(T_SPLIT, 0, sizeof T_SPLIT);
    std::memset(T_DBL_HARD, 0, sizeof T_DBL_HARD);
    std::memset(T_DBL_SOFT, 0, sizeof T_DBL_SOFT);
    // Pair          Split against
    mark(T_SPLIT[1], 1, 10);  // A,A  all
    mark(T_SPLIT[8], 1, 10);  // 8,8  all
    mark(T_SPLIT[2], 2, 7);
    mark(T_SPLIT[3], 2, 7);
    mark(T_SPLIT[7], 2, 7);
    mark(T_SPLIT[4], 5, 6);
    mark(T_SPLIT[6], 2, 6);
    mark(T_SPLIT[9], 2, 6);
    mark(T_SPLIT[9], 8, 9);
    // 5,5 and 10,10 never
    // Total         Double against
    mark(T_DBL_HARD[9], 3, 6);
    mark(T_DBL_HARD[10], 2, 9);
    mark(T_DBL_HARD[11], 2, 10);
    mark(T_DBL_SOFT[13], 5, 6);
    mark(T_DBL_SOFT[14], 5, 6);
    mark(T_DBL_SOFT[15], 4, 6);
    mark(T_DBL_SOFT[16], 4, 6);
    mark(T_DBL_SOFT[17], 3, 6);
    mark(T_DBL_SOFT[18], 3, 6);
}

static inline bool wants_double(int total, bool soft, int up) {
    if (total < 0 || total > 21) return false;
    return soft ? T_DBL_SOFT[total][up] : T_DBL_HARD[total][up];
}

static inline bool wants_stand(int total, bool soft, int up) {
    if (soft) return total >= 19 || (total == 18 && up >= 2 && up <= 8);
    if (total >= 17) return true;
    if (total >= 13) return up >= 2 && up <= 6;
    if (total == 12) return up >= 4 && up <= 6;
    return false;
}

static inline int hilo(int rank) {
    if (rank >= 2 && rank <= 6) return 1;
    if (rank == 1 || rank == 10) return -1;
    return 0;
}

// ----------------------------------------------------------------- config ---

struct Cfg {
    int cut = 234;
    int natural_payout_tenths = 15;
    int dealer_hits_soft17 = 0;
    int dealer_plays_when_all_bust = 1;
    int burn_cards = 0;
    int other_seats = 0;
    int hole_visibility = 0;  // 0 always, 1 when_played, 2 never
    int64_t miss_ppm = 0;
    int miss_aware = 1;
    int burn_count_known = 1;
    int estimator_naive = 0;  // 0 pool, 1 naive
    int join_mid_shoe = 0;
    int phantom_seat = 1;
    int no_mid_shoe_entry = 0;
    int tc_threshold = 2;
    int start_balance_tenths = 1000;
    int target_wagers = 100;
    int max_observed = 0;
    int window = 100;

    // 64-bit on purpose: at miss_ppm = 1,000,000 the threshold is 2^32 (every card missed)
    uint64_t miss_threshold() const { return ((uint64_t)miss_ppm << 32) / 1000000ULL; }

    bool reference_information_model() const {
        return phantom_seat && !no_mid_shoe_entry && hole_visibility == 0 && miss_ppm == 0 && cut >= 156;
    }
    void validate() const {
        auto bad = [](const char* m) { throw std::runtime_error(m); };
        if (cut < 30 || cut > 260) bad("cut must be between 30 and 260");
        if (natural_payout_tenths != 12 && natural_payout_tenths != 15) bad("natural_payout_tenths must be 12 or 15");
        if (other_seats < 0 || other_seats > MAX_SEATS - 1) bad("other_seats must be 0..6");
        if (burn_cards < 0 || burn_cards > 10) bad("burn_cards must be 0..10");
        if (miss_ppm < 0 || miss_ppm > 1000000) bad("miss_ppm must be 0..1000000");
        if (hole_visibility < 0 || hole_visibility > 2) bad("bad hole_visibility");
        if (start_balance_tenths < 0 || target_wagers < 1 || window < 1) bad("bad session parameters");
        if (max_observed == 0 && !reference_information_model())
            bad("max_observed must be > 0 for any non-reference condition");
    }
};

// ------------------------------------------------------------------ round ---

struct SeatOut {
    int net = 0;
    int committed = 0;
    bool natural = false;
    bool natural_win = false;
    bool blocked = false;
    bool any_live = false;
    int nh = 0;
    int total[MAX_HANDS];
    int stake[MAX_HANDS];
};

struct RoundOut {
    SeatOut seat[MAX_SEATS];
    int n = 0;
    int up = 0, hole = 0;
    bool dealer_natural = false;
    bool dealer_played = false;
    int dealer_total = 0;
    int start_pos = 0, hole_pos = 0, end_pos = 0;
};

static inline int best_total(int hard, bool ace) { return hard + ((ace && hard <= 11) ? 10 : 0); }

// One seat: the original hand and any split hands, depth first.  `unit_cap`
// is the most units the seat may commit this round.
static void play_seat(int first, int second, int up, Shoe& shoe, int unit_cap, SeatOut& out) {
    int n_hands = 1, n_doubles = 0;
    int pending[MAX_HANDS];
    int n_pending = 0;
    int c0 = first, c1 = second;
    bool from_split = false;
    out = SeatOut();

    for (;;) {
        int stake = 1;
        int hard;
        bool ace;
        if (from_split && c0 == 1) {
            // split aces receive exactly one card and no decision
            hard = c0 + c1;
            ace = true;
        } else {
            if (c0 == c1 && T_SPLIT[c0][up] && n_hands < MAX_HANDS) {
                if (n_hands + n_doubles < unit_cap) {
                    ++n_hands;
                    pending[n_pending++] = c1;
                    c1 = shoe.draw();
                    from_split = true;
                    continue;
                } else if (n_hands + n_doubles < MAX_UNITS) {
                    out.blocked = true;
                }
            }
            hard = c0 + c1;
            ace = (c0 == 1 || c1 == 1);
            bool soft = ace && hard <= 11;
            int total = hard + (soft ? 10 : 0);
            bool wd = wants_double(total, soft, up);
            if (wd && n_hands + n_doubles < unit_cap) {
                ++n_doubles;
                stake = 2;
                int c = shoe.draw();
                hard += c;
                ace = ace || c == 1;
            } else {
                if (wd && n_hands + n_doubles < MAX_UNITS) out.blocked = true;
                for (;;) {
                    soft = ace && hard <= 11;
                    total = hard + (soft ? 10 : 0);
                    if (wants_stand(total, soft, up)) break;
                    int c = shoe.draw();
                    hard += c;
                    ace = ace || c == 1;
                }
            }
        }
        int total = best_total(hard, ace);
        out.total[out.nh] = total;
        out.stake[out.nh] = stake;
        ++out.nh;
        out.committed += stake;
        if (total <= 21) out.any_live = true;
        if (n_pending == 0) break;
        c0 = pending[--n_pending];
        c1 = shoe.draw();
        from_split = true;
    }
}

static void play_round(Shoe& shoe, const Cfg& cfg, const int* caps, int n, RoundOut& rr) {
    int firsts[MAX_SEATS], seconds[MAX_SEATS];
    rr.n = n;
    rr.start_pos = shoe.used;
    for (int s = 0; s < n; ++s) firsts[s] = shoe.draw();
    int up = shoe.draw();
    for (int s = 0; s < n; ++s) seconds[s] = shoe.draw();
    rr.hole_pos = shoe.used;
    int hole = shoe.draw();
    rr.up = up;
    rr.hole = hole;

    int dhard = up + hole;
    bool dace = (up == 1 || hole == 1);
    rr.dealer_natural = (dhard == 11 && dace);
    rr.dealer_played = false;

    if (rr.dealer_natural) {
        for (int s = 0; s < n; ++s) {
            SeatOut& o = rr.seat[s];
            o = SeatOut();
            int h = firsts[s] + seconds[s];
            bool nat = (h == 11 && (firsts[s] == 1 || seconds[s] == 1));
            o.natural = nat;
            o.net = nat ? 0 : -UNIT;
            o.committed = 1;
            o.nh = 1;
            o.total[0] = best_total(h, firsts[s] == 1 || seconds[s] == 1);
            o.stake[0] = 1;
        }
    } else {
        bool any_played = false, any_live = false;
        for (int s = 0; s < n; ++s) {
            SeatOut& o = rr.seat[s];
            int h = firsts[s] + seconds[s];
            if (h == 11 && (firsts[s] == 1 || seconds[s] == 1)) {
                o = SeatOut();
                o.natural = o.natural_win = true;
                o.net = cfg.natural_payout_tenths;
                o.committed = 1;
                o.nh = 1;
                o.total[0] = 21;
                o.stake[0] = 1;
            } else {
                play_seat(firsts[s], seconds[s], up, shoe, caps[s], o);
                any_played = true;
                any_live = any_live || o.any_live;
            }
        }
        rr.dealer_played = any_played && (cfg.dealer_plays_when_all_bust || any_live);
        if (rr.dealer_played) {
            for (;;) {
                bool soft = dace && dhard <= 11;
                int total = dhard + (soft ? 10 : 0);
                if (total > 17 || (total == 17 && !(soft && cfg.dealer_hits_soft17))) break;
                int c = shoe.draw();
                dhard += c;
                dace = dace || c == 1;
            }
        }
        int dtotal = best_total(dhard, dace);
        for (int s = 0; s < n; ++s) {
            SeatOut& o = rr.seat[s];
            if (o.natural_win) continue;
            int units = 0;
            for (int i = 0; i < o.nh; ++i) {
                int t = o.total[i];
                if (t > 21) units -= o.stake[i];
                else if (dtotal > 21 || t > dtotal) units += o.stake[i];
                else if (t < dtotal) units -= o.stake[i];
            }
            o.net = units * UNIT;
        }
    }
    rr.dealer_total = best_total(dhard, dace);
    rr.end_pos = shoe.used;
}

static inline bool hole_revealed(const Cfg& cfg, const RoundOut& rr) {
    if (cfg.hole_visibility == 0) return true;
    if (cfg.hole_visibility == 1) return rr.dealer_natural || rr.dealer_played;
    return false;
}

// --------------------------------------------------------------- observer ---
// The only thing a selection decision may read.  It never touches the shoe.

struct Observer {
    bool naive = false;
    int tc_threshold = 2;
    bool confirmed = false;
    int running = 0, seen = 0, unseen_known = 0;

    void on_shuffle(int known_burn) {
        confirmed = true;
        running = 0;
        seen = 0;
        unseen_known = known_burn;
    }
    void mark_unknown() {
        confirmed = false;
        running = 0;
        seen = 0;
        unseen_known = 0;
    }
    inline void see(int rank) {
        running += hilo(rank);
        ++seen;
    }
    inline void unseen() { ++unseen_known; }
    inline int remaining_estimate() const { return naive ? SHOE_SIZE - seen - unseen_known : SHOE_SIZE - seen; }
    inline bool selects() const { return confirmed && 52 * running >= tc_threshold * remaining_estimate(); }
};

// ---------------------------------------------------------------- session ---

enum {
    R_OBSERVED, R_SCORED, R_NET, R_COMMITTED, R_MAX_DD, R_MIN_BAL, R_NATURAL_WINS, R_FT_BETS,
    R_FT_NET, R_FT_COMMITTED, R_REG_NET, R_REG_COMMITTED, R_CTL_NET, R_FLAGS, R_UNKNOWN_ROUNDS,
    R_CTL_COMMITTED, NFIELDS
};
enum { F_INCOMPLETE = 1, F_BROKE = 2, F_BLOCKED = 4, F_REG_SHORT = 8, F_CTL_SHORT = 16, F_SIXFIVE_SHORT = 32, F_CAPPED = 64 };

struct Record {
    int32_t f[NFIELDS];
};

static const int32_t PATH_EMPTY = INT32_MIN;

static void do_shuffle(Shoe& shoe, Observer& obs, const Cfg& cfg) {
    shoe.shuffle();
    for (int i = 0; i < cfg.burn_cards; ++i) shoe.draw();
    obs.on_shuffle(cfg.burn_count_known ? cfg.burn_cards : 0);
}

// `path`, when not null, receives the balance after each scored wager
// (cfg.target_wagers slots, PATH_EMPTY where no wager was scored).
static void run_session(const Cfg& cfg, Rng& shoe_rng, Rng& ctl_rng, Rng& obs_rng, Rng& aux_rng, Record& rec, int32_t* path) {
    Shoe shoe, fresh;
    shoe.rng = &shoe_rng;
    fresh.rng = &ctl_rng;
    Observer obs;
    obs.naive = cfg.estimator_naive != 0;
    obs.tc_threshold = cfg.tc_threshold;
    const uint64_t miss_threshold = cfg.miss_threshold();
    const int table_seats = (cfg.phantom_seat ? 1 : 0) + cfg.other_seats;
    RoundOut rr, cr;
    int caps[MAX_SEATS];

    do_shuffle(shoe, obs, cfg);
    if (cfg.join_mid_shoe) {
        int target = (int)aux_rng.below((uint32_t)cfg.cut);
        if (table_seats > 0) {
            for (int s = 0; s < table_seats; ++s) caps[s] = MAX_UNITS;
            while (shoe.used < target) play_round(shoe, cfg, caps, table_seats, rr);
        }
        obs.mark_unknown();
    }

    const int start = cfg.start_balance_tenths;
    int bal = start, reg = start, ctl = start;
    int peak = start, min_bal = start, max_dd = 0;
    int observed = 0, scored = 0, committed = 0, natural_wins = 0;
    int ft_bets = 0, ft_net = 0, ft_committed = 0;
    int reg_committed = 0, ctl_committed = 0;
    int flags = 0, unknown_rounds = 0;
    int round_in_shoe = 0;
    bool played_prev = false;
    if (path)
        for (int i = 0; i < cfg.target_wagers; ++i) path[i] = PATH_EMPTY;

    while (scored < cfg.target_wagers) {
        if (cfg.max_observed && observed >= cfg.max_observed) {
            flags |= F_CAPPED;
            break;
        }
        if (bal < UNIT) {
            flags |= F_BROKE;
            break;
        }
        if (shoe.used >= cfg.cut) {
            do_shuffle(shoe, obs, cfg);
            round_in_shoe = 0;
            played_prev = false;
        }

        // decision: only the observer's knowledge is consulted
        bool flagged = obs.selects();
        if (cfg.no_mid_shoe_entry && round_in_shoe > 0 && !played_prev) flagged = false;
        if (!obs.confirmed) ++unknown_rounds;

        ++observed;
        const bool in_window = observed <= cfg.window;
        const bool ours = cfg.phantom_seat || flagged;
        const int n_seats = (ours ? 1 : 0) + cfg.other_seats;
        ++round_in_shoe;
        played_prev = flagged;
        if (n_seats == 0) continue;

        for (int s = 0; s < n_seats; ++s) caps[s] = MAX_UNITS;
        if (ours && flagged) caps[0] = std::min(MAX_UNITS, bal / UNIT);
        play_round(shoe, cfg, caps, n_seats, rr);

        if (ours) {
            const SeatOut& s = rr.seat[0];
            if (in_window && cfg.phantom_seat) {
                if (reg < s.committed * UNIT) flags |= F_REG_SHORT;
                reg += s.net;
                reg_committed += s.committed;
            }
            if (flagged) {
                if (s.blocked) flags |= F_BLOCKED;
                if (cfg.natural_payout_tenths == 15 && bal - 3 * natural_wins < s.committed * UNIT) flags |= F_SIXFIVE_SHORT;
                bal += s.net;
                committed += s.committed;
                natural_wins += s.natural_win ? 1 : 0;
                if (bal > peak) peak = bal;
                if (peak - bal > max_dd) max_dd = peak - bal;
                if (bal < min_bal) min_bal = bal;
                if (in_window) {
                    ++ft_bets;
                    ft_net += s.net;
                    ft_committed += s.committed;
                }
                if (path) path[scored] = bal;
                ++scored;
                if (cfg.phantom_seat) {
                    if (ctl >= UNIT) {
                        fresh.shuffle();
                        int ccaps[MAX_SEATS];
                        for (int k = 0; k < n_seats; ++k) ccaps[k] = MAX_UNITS;
                        ccaps[0] = std::min(MAX_UNITS, ctl / UNIT);
                        play_round(fresh, cfg, ccaps, n_seats, cr);
                        if (cr.seat[0].blocked) flags |= F_CTL_SHORT;
                        ctl += cr.seat[0].net;
                        ctl_committed += cr.seat[0].committed;
                    } else {
                        flags |= F_CTL_SHORT;
                    }
                }
            }
        }

        // observation: update knowledge for the next decision
        const bool reveal = hole_revealed(cfg, rr);
        for (int k = rr.start_pos; k < rr.end_pos; ++k) {
            bool missed = miss_threshold > 0 && (uint64_t)obs_rng.next32() < miss_threshold;
            if (k == rr.hole_pos && !reveal) obs.unseen();
            else if (missed) {
                if (cfg.miss_aware) obs.unseen();
            } else obs.see(shoe.cards[k]);
        }
    }
    if (scored < cfg.target_wagers) flags |= F_INCOMPLETE;

    rec.f[R_OBSERVED] = observed;
    rec.f[R_SCORED] = scored;
    rec.f[R_NET] = bal - start;
    rec.f[R_COMMITTED] = committed;
    rec.f[R_MAX_DD] = max_dd;
    rec.f[R_MIN_BAL] = min_bal;
    rec.f[R_NATURAL_WINS] = natural_wins;
    rec.f[R_FT_BETS] = ft_bets;
    rec.f[R_FT_NET] = ft_net;
    rec.f[R_FT_COMMITTED] = ft_committed;
    rec.f[R_REG_NET] = reg - start;
    rec.f[R_REG_COMMITTED] = reg_committed;
    rec.f[R_CTL_NET] = ctl - start;
    rec.f[R_FLAGS] = flags;
    rec.f[R_UNKNOWN_ROUNDS] = unknown_rounds;
    rec.f[R_CTL_COMMITTED] = ctl_committed;
}

// ------------------------------------------------------------------- args ---

typedef std::map<std::string, std::string> KV;

static KV parse_kv(int argc, char** argv, int from) {
    KV kv;
    for (int i = from; i < argc; ++i) {
        std::string a = argv[i];
        size_t eq = a.find('=');
        if (eq == std::string::npos) throw std::runtime_error("expected key=value, got: " + a);
        kv[a.substr(0, eq)] = a.substr(eq + 1);
    }
    return kv;
}

static long long take_int(KV& kv, const char* key, long long def) {
    auto it = kv.find(key);
    if (it == kv.end()) return def;
    long long v = std::stoll(it->second);
    kv.erase(it);
    return v;
}

static std::string take_str(KV& kv, const char* key, const std::string& def) {
    auto it = kv.find(key);
    if (it == kv.end()) return def;
    std::string v = it->second;
    kv.erase(it);
    return v;
}

static Cfg take_cfg(KV& kv) {
    Cfg c;
    c.cut = (int)take_int(kv, "cut", c.cut);
    c.natural_payout_tenths = (int)take_int(kv, "natural_payout_tenths", c.natural_payout_tenths);
    c.dealer_hits_soft17 = (int)take_int(kv, "dealer_hits_soft17", c.dealer_hits_soft17);
    c.dealer_plays_when_all_bust = (int)take_int(kv, "dealer_plays_when_all_bust", c.dealer_plays_when_all_bust);
    c.burn_cards = (int)take_int(kv, "burn_cards", c.burn_cards);
    c.other_seats = (int)take_int(kv, "other_seats", c.other_seats);
    std::string hv = take_str(kv, "hole_visibility", "always");
    if (hv == "always") c.hole_visibility = 0;
    else if (hv == "when_played") c.hole_visibility = 1;
    else if (hv == "never") c.hole_visibility = 2;
    else throw std::runtime_error("hole_visibility must be always|when_played|never");
    c.miss_ppm = take_int(kv, "miss_ppm", c.miss_ppm);
    c.miss_aware = (int)take_int(kv, "miss_aware", c.miss_aware);
    c.burn_count_known = (int)take_int(kv, "burn_count_known", c.burn_count_known);
    std::string est = take_str(kv, "estimator", "pool");
    if (est == "pool") c.estimator_naive = 0;
    else if (est == "naive") c.estimator_naive = 1;
    else throw std::runtime_error("estimator must be pool|naive");
    c.join_mid_shoe = (int)take_int(kv, "join_mid_shoe", c.join_mid_shoe);
    c.phantom_seat = (int)take_int(kv, "phantom_seat", c.phantom_seat);
    c.no_mid_shoe_entry = (int)take_int(kv, "no_mid_shoe_entry", c.no_mid_shoe_entry);
    c.tc_threshold = (int)take_int(kv, "tc_threshold", c.tc_threshold);
    c.start_balance_tenths = (int)take_int(kv, "start_balance_tenths", c.start_balance_tenths);
    c.target_wagers = (int)take_int(kv, "target_wagers", c.target_wagers);
    c.max_observed = (int)take_int(kv, "max_observed", c.max_observed);
    c.window = (int)take_int(kv, "window", c.window);
    return c;
}

static void reject_leftovers(const KV& kv) {
    if (!kv.empty()) throw std::runtime_error("unknown argument: " + kv.begin()->first);
}

static void write_file(const std::string& path, const void* data, size_t bytes) {
    FILE* f = std::fopen(path.c_str(), "wb");
    if (!f) throw std::runtime_error("cannot open for writing: " + path);
    size_t w = bytes ? std::fwrite(data, 1, bytes, f) : 0;
    std::fclose(f);
    if (w != bytes) throw std::runtime_error("short write: " + path);
}

static void print_summary(const std::vector<Record>& recs, double seconds, int threads) {
    long long so = 0, ss = 0, sn = 0, ahead = 0, behind = 0, inc = 0;
    for (const Record& r : recs) {
        so += r.f[R_OBSERVED];
        ss += r.f[R_SCORED];
        sn += r.f[R_NET];
        ahead += r.f[R_NET] > 0;
        behind += r.f[R_NET] < 0;
        inc += (r.f[R_FLAGS] & F_INCOMPLETE) != 0;
    }
    std::printf(
        "{\"core_version\":\"%s\",\"sessions\":%lld,\"sum_observed\":%lld,\"sum_scored\":%lld,"
        "\"sum_net_tenths\":%lld,\"n_ahead\":%lld,\"n_behind\":%lld,\"n_incomplete\":%lld,"
        "\"threads\":%d,\"elapsed_sec\":%.3f}\n",
        CORE_VERSION, (long long)recs.size(), so, ss, sn, ahead, behind, inc, threads, seconds);
}

// ------------------------------------------------------------------ modes ---

static int mode_sim(int argc, char** argv) {
    KV kv = parse_kv(argc, argv, 2);
    Cfg cfg = take_cfg(kv);
    long long sessions = take_int(kv, "sessions", 1000);
    uint64_t seed = (uint64_t)take_int(kv, "seed", 1);
    long long first = take_int(kv, "first", 0);
    int threads = (int)take_int(kv, "threads", 0);
    long long n_paths = take_int(kv, "n_paths", 0);
    std::string out = take_str(kv, "out", "");
    std::string paths_out = take_str(kv, "paths_out", "");
    reject_leftovers(kv);
    cfg.validate();
    if (sessions < 0) throw std::runtime_error("sessions must be >= 0");
    if (threads <= 0) threads = (int)std::max(1u, std::thread::hardware_concurrency());
    if (n_paths > sessions) n_paths = sessions;

    std::vector<Record> recs((size_t)sessions);
    std::vector<int32_t> paths((size_t)n_paths * (size_t)cfg.target_wagers);
    std::atomic<long long> next(0);
    std::atomic<bool> failed(false);
    std::string error;
    auto t0 = std::chrono::steady_clock::now();
    auto worker = [&]() {
        try {
            Rng a, b, c, d;
            for (;;) {
                long long lo = next.fetch_add(256);
                if (lo >= sessions || failed.load()) break;
                long long hi = std::min(sessions, lo + 256);
                for (long long i = lo; i < hi; ++i) {
                    uint64_t idx = (uint64_t)(first + i);
                    session_rng(a, seed, idx, 0);
                    session_rng(b, seed, idx, 1);
                    session_rng(c, seed, idx, 2);
                    session_rng(d, seed, idx, 3);
                    int32_t* path = i < n_paths ? &paths[(size_t)i * (size_t)cfg.target_wagers] : nullptr;
                    run_session(cfg, a, b, c, d, recs[(size_t)i], path);
                }
            }
        } catch (const std::exception& e) {
            if (!failed.exchange(true)) error = e.what();
        }
    };
    std::vector<std::thread> pool;
    for (int t = 0; t < threads; ++t) pool.emplace_back(worker);
    for (auto& t : pool) t.join();
    if (failed.load()) throw std::runtime_error(error);
    double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();

    if (!out.empty()) write_file(out, recs.data(), recs.size() * sizeof(Record));
    if (!paths_out.empty()) write_file(paths_out, paths.data(), paths.size() * sizeof(int32_t));
    print_summary(recs, secs, threads);
    return 0;
}

// Replays the frozen program's two Mersenne Twister streams per run (seeds
// 288409+run and 229842+run, shared across that run's sessions) through this
// independent engine.  Records are written run-major, in session order.
static int mode_refstream(int argc, char** argv) {
    KV kv = parse_kv(argc, argv, 2);
    int runs = (int)take_int(kv, "runs", 8);
    long long trials = take_int(kv, "trials", 62500);
    int threads = (int)take_int(kv, "threads", 0);
    std::string out = take_str(kv, "out", "");
    reject_leftovers(kv);
    if (threads <= 0) threads = (int)std::max(1u, std::thread::hardware_concurrency());
    Cfg cfg;  // the reference model
    cfg.validate();

    std::vector<Record> recs((size_t)runs * (size_t)trials);
    std::atomic<int> next(0);
    std::atomic<bool> failed(false);
    std::string error;
    auto t0 = std::chrono::steady_clock::now();
    auto worker = [&]() {
        try {
            for (;;) {
                int run = next.fetch_add(1);
                if (run >= runs || failed.load()) break;
                Rng shoe_rng, fresh_rng, unused_obs, unused_aux;
                shoe_rng.seed_mt((uint32_t)(288409 + run));
                fresh_rng.seed_mt((uint32_t)(229842 + run));
                unused_obs.seed_pcg(1, 1);
                unused_aux.seed_pcg(2, 2);
                for (long long t = 0; t < trials; ++t)
                    run_session(cfg, shoe_rng, fresh_rng, unused_obs, unused_aux, recs[(size_t)run * (size_t)trials + (size_t)t], nullptr);
            }
        } catch (const std::exception& e) {
            if (!failed.exchange(true)) error = e.what();
        }
    };
    std::vector<std::thread> pool;
    for (int t = 0; t < threads; ++t) pool.emplace_back(worker);
    for (auto& t : pool) t.join();
    if (failed.load()) throw std::runtime_error(error);
    double secs = std::chrono::duration<double>(std::chrono::steady_clock::now() - t0).count();
    if (!out.empty()) write_file(out, recs.data(), recs.size() * sizeof(Record));
    print_summary(recs, secs, threads);
    return 0;
}

// Each stdin line is "cap,cap,...;card card card ..." - one round on a
// prescribed shoe.  Output mirrors what the Python engine reports.
static int mode_rounds(int argc, char** argv) {
    KV kv = parse_kv(argc, argv, 2);
    Cfg cfg = take_cfg(kv);
    reject_leftovers(kv);
    std::string line;
    while (std::getline(std::cin, line)) {
        if (line.empty()) continue;
        size_t semi = line.find(';');
        if (semi == std::string::npos) {
            std::printf("ERR syntax\n");
            continue;
        }
        int caps[MAX_SEATS];
        int n = 0;
        {
            std::string left = line.substr(0, semi);
            std::replace(left.begin(), left.end(), ',', ' ');
            std::istringstream ls(left);
            int v;
            while (ls >> v && n < MAX_SEATS) caps[n++] = v;
        }
        Shoe shoe;
        shoe.fixed = true;
        shoe.limit = 0;
        {
            std::istringstream rs(line.substr(semi + 1));
            int v;
            while (rs >> v && shoe.limit < SHOE_SIZE) shoe.cards[shoe.limit++] = (uint8_t)v;
        }
        if (n < 1) {
            std::printf("ERR seats\n");
            continue;
        }
        RoundOut rr;
        try {
            play_round(shoe, cfg, caps, n, rr);
        } catch (const std::exception&) {
            std::printf("ERR exhausted\n");
            continue;
        }
        std::printf("%d %d %d %d %d", rr.end_pos, (int)rr.dealer_natural, (int)rr.dealer_played, rr.dealer_total, rr.hole_pos);
        for (int s = 0; s < n; ++s) {
            const SeatOut& o = rr.seat[s];
            std::printf(" | %d %d %d %d %d %d", o.net, o.committed, (int)o.natural, (int)o.natural_win, (int)o.blocked, o.nh);
            for (int i = 0; i < o.nh; ++i) std::printf(" %d:%d", o.total[i], o.stake[i]);
        }
        std::printf("\n");
    }
    return 0;
}

static int mode_tables() {
    for (int r = 1; r <= 10; ++r)
        for (int u = 1; u <= 10; ++u) std::printf("split %d %d %d\n", r, u, (int)T_SPLIT[r][u]);
    for (int soft = 0; soft <= 1; ++soft)
        for (int t = 4; t <= 21; ++t)
            for (int u = 1; u <= 10; ++u) {
                std::printf("double %d %d %d %d\n", t, soft, u, (int)wants_double(t, soft != 0, u));
                std::printf("stand %d %d %d %d\n", t, soft, u, (int)wants_stand(t, soft != 0, u));
            }
    for (int r = 1; r <= 10; ++r) std::printf("hilo %d %d\n", r, hilo(r));
    return 0;
}

static int mode_rng(int argc, char** argv) {
    if (argc < 5) throw std::runtime_error("usage: bjcore rng <initstate> <initseq> <n>");
    Rng r;
    r.seed_pcg(std::stoull(argv[2]), std::stoull(argv[3]));
    int n = std::atoi(argv[4]);
    for (int i = 0; i < n; ++i) {
        uint32_t raw = r.next32();  // sequenced explicitly: argument order is unspecified
        uint32_t bounded = r.below((uint32_t)(SHOE_SIZE - (i % SHOE_SIZE)));
        std::printf("%u %u\n", raw, bounded);
    }
    return 0;
}

int main(int argc, char** argv) {
    init_tables();
    try {
        std::string mode = argc > 1 ? argv[1] : "";
        if (mode == "version") {
            std::printf("%s\n", CORE_VERSION);
            return 0;
        }
        if (mode == "tables") return mode_tables();
        if (mode == "rng") return mode_rng(argc, argv);
        if (mode == "rounds") return mode_rounds(argc, argv);
        if (mode == "sim") return mode_sim(argc, argv);
        if (mode == "refstream") return mode_refstream(argc, argv);
        std::fprintf(stderr, "usage: bjcore version|tables|rng|rounds|sim|refstream [key=value ...]\n");
        return 2;
    } catch (const std::exception& e) {
        std::fprintf(stderr, "bjcore error: %s\n", e.what());
        return 1;
    }
}
