// Test oracle built around the FROZEN source, without editing it.
//
// reference/equal.cpp is included verbatim.  Two macros redirect names before
// the include:
//   * `main` becomes `frozen_main`, so this file can supply its own main.
//   * `uniform_int_distribution` becomes `RiggedDist`, a stand-in that picks the
//     swap position holding the next card of a prescribed sequence.
// The frozen Deck, Hand, split/dbl/stand and Game code run unchanged, so the
// oracle answers "what does the frozen program do with exactly these cards?".
//
// Modes:
//   frozen_oracle tables   dump split/dbl/stand truth tables
//   frozen_oracle rounds   stdin: one line of card ranks per round;
//                          stdout: "<cards used> <net x10> <cost> <natural> <hands> total:stake ..."
//
// Build: g++ -O1 -std=c++17 -I reference tests/oracle/frozen_oracle.cpp -o build/frozen_oracle

#include <algorithm>
#include <cassert>
#include <cmath>
#include <iostream>
#include <random>
#include <sstream>
#include <string>
#include <vector>

static std::vector<int> g_wanted;  // prescribed card sequence
static size_t g_next = 0;
static bool g_exhausted = false;
static int rigged_pick(int lo, int hi);

template <class T>
struct RiggedDist {
    int lo, hi;
    RiggedDist(int a, int b) : lo(a), hi(b) {}
    template <class G>
    int operator()(G&) { return rigged_pick(lo, hi); }
};

#define uniform_int_distribution RiggedDist
#define main frozen_main
#include "equal.cpp"
#undef main
#undef uniform_int_distribution

static Deck* g_deck = nullptr;

static int rigged_pick(int lo, int hi) {
    if (g_next >= g_wanted.size()) {
        g_exhausted = true;  // hand back any card; the caller reports the round as exhausted
        return lo;
    }
    int want = g_wanted[g_next++];
    for (int j = lo; j <= hi; ++j)
        if (g_deck->cards[j] == want) return j;
    g_exhausted = true;
    return lo;
}

int main(int argc, char** argv) {
    std::string mode = argc > 1 ? argv[1] : "";
    if (mode == "tables") {
        for (int r = 1; r <= 10; ++r)
            for (int d = 1; d <= 10; ++d) std::cout << "split " << r << " " << d << " " << split(r, d) << "\n";
        // every (total, soft) a real hand can show
        for (int soft = 0; soft <= 1; ++soft)
            for (int t = 4; t <= 21; ++t) {
                Hand h;
                if (soft) {
                    if (t < 12) continue;
                    h.add(1);
                    h.add(t - 11);  // ace + (t-11): t=12 is A,A
                } else {
                    // a hard total with no usable ace: split into two non-ace cards where possible
                    int a = std::min(10, t - 2), b = t - a;
                    if (b > 10) {  // 21 needs three cards
                        h.add(10); h.add(9); h.add(2);
                        a = b = 0;
                    }
                    if (a) { h.add(a); h.add(b); }
                }
                if (h.total() != t || h.soft() != (soft != 0)) continue;
                for (int d = 1; d <= 10; ++d) {
                    std::cout << "double " << t << " " << soft << " " << d << " " << dbl(h, d) << "\n";
                    std::cout << "stand " << t << " " << soft << " " << d << " " << stand(h, d) << "\n";
                }
            }
        return 0;
    }
    if (mode == "rounds") {
        std::string line;
        while (std::getline(std::cin, line)) {
            if (line.empty()) continue;
            g_wanted.clear();
            g_next = 0;
            g_exhausted = false;
            std::istringstream ls(line);
            int v;
            while (ls >> v) g_wanted.push_back(v);
            Deck deck(1);
            g_deck = &deck;
            Game g{deck};
            double net = g.net(true);
            if (g_exhausted) {
                std::cout << "ERR exhausted\n";
                continue;
            }
            std::cout << deck.i << " " << (long long)std::llround(net * 10) << " " << g.cost << " " << (g.natural ? 1 : 0) << " " << g.c;
            for (int k = 0; k < g.c; ++k) std::cout << " " << g.v[k] << ":" << g.bet[k];
            std::cout << "\n";
        }
        return 0;
    }
    std::cerr << "usage: frozen_oracle tables|rounds\n";
    return 2;
}
