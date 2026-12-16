# Claude build prompt | Offline blackjack experiment

Build and run a local, reproducible blackjack simulator and a replay tool for completed recordings. I use Windows and VS Code. Start with the reference experiment below, then test whether its apparent advantage survives realistic information limits. Give me working source, tests, a small synthetic example, a Windows quick start, and a report with the actual results of the tests you ran. If something cannot be run, label it unverified. Keep everything offline with pretend money. No account access, live play, wagering integration or deposits.

The main question is whether selecting rounds based on the cards already dealt improves the average net result after 100 initial wagers. Also show how often the player finishes ahead and how long it takes. These are three different outcomes. Do not optimize against the benchmark numbers or assume a real casino can be beaten.

## 1. Reproduce the original experiment

Use the C++ source at the end as a frozen comparison. Implement an independent version with a small Python command line interface and automated tests. A compiled core is fine. Give me a fast test mode and a full run. Save the configuration, seeds, code version and data hash for each run.

- Start every session at $100 with a fresh six-deck shoe, 312 cards sampled without replacement. Treat face cards as 10. Shuffle before the next round once at least 234 cards have been used. Finish the current round first. Reset the count at each shuffle.
- A single virtual seat plays every round, even while the selective strategy observes. Selection changes which results enter the balance. It never changes the cards dealt in this reference model. A round means one original hand, including any split hands. A push counts as a played round.
- Before the first card of the round, take the running count from earlier completed rounds only. Start at zero. Add 1 for each 2 through 6, zero for 7 through 9, and subtract 1 for each 10, face card or ace. In the reference model every card becomes known after the round, including the dealer's down card.
- True count equals running count divided by decks remaining. Use full precision. The exact selection test is `52 * running_count >= 2 * (312 - cards_used)`. A count of +7 with four decks left fails. A count of +8 with four decks left passes. Do not round. The count decides participation only.
- Score a fixed $1 initial stake on selected rounds and $0 on skipped rounds. Charge all split and double stakes. No increase after a win or loss. Continue across shuffles until 100 initial wagers are scored. Report total rounds observed, including those 100. Show a separate fixed-time comparison over 100 observed rounds, including sessions with no bets.
- Deal player, dealer upcard, player, dealer down card. Resolve naturals before any decisions. Two naturals push. A winning original two-card 21 earns $1.50 net. A split 21 earns ordinary even money. The dealer stands on all 17s, including soft 17. No insurance, surrender or side bets.
- Aces count as 1 or 11. A hand is soft when an ace can count as 11 without busting. Split before considering a double. Play split hands recursively, first hand to completion before the second hand gets another card. Cap at four hands total. Split aces get one additional card each, no resplitting aces. Doubling after other splits is allowed. A double adds one equal stake and takes exactly one more card. Limit total committed units to eight.
- Match the reference quirks explicitly. The dealer completes the hand after all players bust unless a natural already ended the round. All consumed cards enter the next count. The source asserts sufficient funds instead of defining a short-bankroll strategy. In new simulations, track commitments, disallow unaffordable actions, fall through to the next legal decision and stop below $1. Report any affected sessions separately.

## 2. Use the exact decision tables

All ranges are inclusive. A means ace. The dealer column is the visible card. After an unavailable split, evaluate the original hand normally. Try a double only on two cards. After any hit, apply only the stand or hit rule.

| Pair | Split against |
| --- | --- |
| A,A or 8,8 | All, subject to limits |
| 2,2 or 3,3 or 7,7 | 2–7 |
| 4,4 | 5–6 |
| 6,6 | 2–6 |
| 9,9 | 2–6 and 8–9 |
| 5,5 or 10,10 | Never |

| Total | Double against |
| --- | --- |
| Hard 9 | 3–6 |
| Hard 10 | 2–9 |
| Hard 11 | 2–10 |
| Soft 13–14 | 5–6 |
| Soft 15–16 | 4–6 |
| Soft 17–18 | 3–6 |
| All others | Never |

| Total after checking split and double | Stand against |
| --- | --- |
| Hard 17 or higher | All |
| Hard 13–16 | 2–6 |
| Hard 12 | 4–6 |
| Soft 19 or higher | All |
| Soft 18 | 2–8 |
| All other live hands | Hit |

## 3. Check the results against the frozen benchmark

The original run used 500,000 sessions per comparison. Report 95% confidence intervals for the mean and profit frequency. Compare independent implementations statistically. A different random number library can change the last digits. Never change rules to force agreement. For comparisons sharing cards, use paired session differences.

| Model | Mean final balance | Ahead | Behind | At $90 or less |
| --- | ---: | ---: | ---: | ---: |
| First 100 rounds of the original shoe sequence | $99.5981 | 47.56% | 50.72% | 20.88% |
| Selected rounds, 3 to 2 | $101.3335 | 53.70% | 44.52% | 16.40% |
| Independent shuffled hands at the selected times | $99.6131 | 47.71% | 50.56% | 20.88% |
| Same selected rounds, payout changed to 6 to 5 | $99.7332 | 48.54% | 50.71% | 19.42% |

The selected strategy observed 721.290516 rounds on average, including 100 scored. For the shuffled control, keep the selection times from the original shoe and use an independent fresh six-deck hand each time. Applying the count to the new deck itself would never qualify. For 6 to 5, subtract $0.30 per winning original natural from the selected balance. The approximate 95% interval for the selected mean was $101.30 to $101.36. This describes simulation noise only. The assumed rules, visibility and participation rights remain unverified.

## 4. Challenge the assumptions

1. Test the count at the exact boundary, after a shuffle and immediately before the cut. Test dealer soft 17, demotion of a soft ace, two naturals, a split 21, resplit limits, double after split, multiple split losses, balance limits and pushes. Mutating a future card must never change an earlier selection.
2. Change one condition at a time. Try shuffling halfway through, hidden down cards, unknown burn cards, incomplete observations, a dealer who stops after all players bust, several occupied seats, and no mid-shoe entry. Then test realistic combinations. Track the true simulated deck separately from what the observer knows. A hidden rank must never enter the observer count. Mark unknown shoe boundaries and skip scoring until the next confirmed shuffle. Document how remaining cards are estimated.
3. Report average and median net dollars, ahead, tied and behind percentages, lower fifth percentile, maximum drawdown distribution, actual total money wagered, return per initial wager and per dollar committed, skipped rounds, incomplete sessions and observation time when timestamps exist. Keep results per 100 observed rounds separate from results per 100 scored rounds. Include a fixed observation limit for stress tests. Show incomplete sessions even if the model never qualifies.
4. Freeze the strategy before replay. Use completed recordings with permission, verifiable game rules and complete shoe boundaries. Split chronologically by entire shoe, reserve later shoes untouched, and isolate tables if possible. Keep a decision log with the information available before each round. Record exclusions and reasons. Never fill missing cards using later outcomes.
5. Treat historical replay as observational. Score the recorded seat only when the wager, choices and payouts are supported by the record. If the strategy would draw different cards or change seating, mark the unobservable outcome unknown. Report these divergences and possible selection bias. Do not manufacture an alternate result from the next recorded cards. If reliable outcomes are unavailable, report only prediction quality for observed events, such as the first exposed card being a ten-value card or ace. Compare against the fresh-deck probability of 5/13. Keep model-based estimates separate.
6. Estimate uncertainty by resampling whole independent shoes or sessions. Preserve dependence between paired strategies and avoid counting repeated views of the same shoe. Report the confidence interval and data coverage. If there are no usable recordings, demonstrate the importer on labeled synthetic fixtures and say that real-world validation is pending.

Suggested event CSV header

```csv
table_id,shoe_id,round_id,event_index,timestamp,event_type,seat,hand_id,visible_rank,amount,rule_set,source_id
```

Include shuffle, betting close, visible card, hidden card, reveal, action and settlement events. Link each reveal to the original card with a stable card identifier. Extend the schema as needed. Reject duplicates and inconsistent event order. Include a short audit example showing the count before selection, visible events and count after settlement.

## 5. Deliver the build

Provide a runnable local project, a test command, a reproduction command, a replay command, a sample CSV, and a short report. Keep the first version simple. Report discrepancies before adding a user interface. Identify exactly which results are reproduced, which rely on synthetic data, and what evidence is still missing. Do not present a simulated result as an available online opportunity.

Background on the counting convention is available in the [Wizard of Odds Hi-Lo overview](https://wizardofodds.com/games/blackjack/card-counting/high-low/). The precise threshold, flat stake and decision rules here come from the experiment.

## Appendix — Original reproducible C++ experiment

Save this block as `equal.cpp`. It was checked with GCC 14.2 using `g++ -O3 -std=c++17 -fopenmp equal.cpp -o equal`. Run `./equal` on Linux or the equivalent executable on Windows. Keep assertions enabled. Rows can print in any order. Fields are run ID, model ID, session count, observed rounds, sessions ahead, sessions behind, sessions ending at $90 or less, sessions below $1, sum of balances, and sum of squared balances. Model IDs 0 through 3 follow the table order. Sum each model over the eight runs before computing its mean.

```cpp
#include <cmath>
#include <algorithm>
#include <iostream>
#include <random>
#include <cassert>
using namespace std;
struct Hand {
 int t=0; bool ace=false;
 int add(int r){t+=r;ace|=(r==1);return total();}
 bool soft()const{return ace&&t<=11;}
 int total()const{return t+(soft()?10:0);}
};
struct Deck{
 mt19937 rng;
 int cards[312],perm[312],taken=0,i=0;
 Deck(unsigned seed):rng(seed){for(int j=0;j<312;++j)cards[j]=min(10,1+j/24);}
 int draw(){
  assert(i==taken && i<312); if(i==taken){int j=uniform_int_distribution<int>(i,311)(rng);perm[i]=j;swap(cards[i],cards[j]);taken++;}
  return cards[i++];
 }
 void reset(){while(taken){int j=--taken;swap(cards[j],cards[perm[j]]);}i=0;}
};
bool split(int r,int d){
 if(r==1||r==8)return true;
 if(r==2||r==3||r==7)return d>=2&&d<=7;
 if(r==4)return d==5||d==6;
 if(r==6)return d>=2&&d<=6;
 return r==9&&d>=2&&d<=9&&d!=7;
}
bool dbl(Hand p,int d){
 int t=p.total();
 if(!p.soft())return (t==9&&d>=3&&d<=6)||(t==10&&d>=2&&d<=9)||(t==11&&d>=2&&d<=10);
 if(d>6||t>18||t<13)return false;
 return d>=(t<15?5:t<17?4:3);
}
bool stand(Hand p,int d){
 int t=p.total();
 if(p.soft())return t>=19||(t==18&&d>=2&&d<=8);
 return t>=17||(t==12&&d>=4&&d<=6)||(t>=13&&d>=2&&d<=6);
}
struct Game {
 Deck& deck;
 bool natural=false;int h=1,c=0,v[4],bet[4],cost=0,ns=0,nd=0;
 int up;int budget=8;
 void play(int a,int b,bool basic){
  if(basic&&a==b&&h+nd<budget&&h<4&&split(a,up)&&!(a==1&&h>1)){
    h++;ns++;play(a,deck.draw(),basic);play(b,deck.draw(),basic);
    return;
  }
  Hand p;p.add(a);p.add(b);int stake=1;
  if(a==1&&h>1){} // split aces get one card only; split starts with identical rank
  else if(basic&&h+nd<budget&&dbl(p,up)){p.add(deck.draw());stake=2;nd++;}
  else while(basic?!stand(p,up):p.total()<17)p.add(deck.draw());
  v[c]=p.total();bet[c]=stake;c++;cost+=stake;
 }
 double net(bool basic){
  
  int a=deck.draw();up=deck.draw();int b=deck.draw();int hole=deck.draw();
  Hand d;d.add(up);d.add(hole);
  Hand p;p.add(a);p.add(b);
  if(d.total()==21||p.total()==21){natural=p.total()==21&&d.total()!=21;cost=1;return d.total()==p.total()?0:d.total()==21?-1:1.5;}
  play(a,b,basic);
  while(d.total()<17)d.add(deck.draw());
  int r=0;
  for(int i=0;i<c;++i) r+=bet[i]*(v[i]>21?-1:(d.total()>21||v[i]>d.total())?1:v[i]<d.total()?-1:0);
  assert(cost==1+ns+nd && c==h && abs(r)<=cost);
  return r;
 }
};

struct Result {
 long long n=0,obs=0,profit=0,loss=0,low=0,zero=0;
 double total=0,squared=0;
 void add(int r,double cash){
  n++;obs+=r;profit+=cash>100;loss+=cash<100;low+=cash<=90;zero+=cash<1;total+=cash;squared+=cash*cash;
 }
};
int main(){
#pragma omp parallel for schedule(dynamic)
for(int run=0;run<8;run++){
 Deck shoe(288409+run),fresh(229842+run);
 Result stats[4];
 for(int trial=0;trial<62500;trial++){
  int rc=0,r=0,n=0;
  shoe.reset();
  double regular=100,sel=100,control=100;
  int naturals=0;
  while(n<100){
   if(shoe.i>=234) {shoe.reset();rc=0;}
   int pos=shoe.i;
   bool flagged=rc*52>=2*(312-pos);
   Game g{shoe}; double a=g.net(true);
   if(r<100){assert(regular>=g.cost);regular+=a;}
   r++;
   if(flagged){
    fresh.reset(); Game z{fresh}; double b=z.net(true);
    assert(sel>=g.cost&&control>=z.cost&&sel-.3*naturals>=g.cost);
    sel+=a;control+=b;naturals+=g.natural;n++;
   }
   for(int k=pos;k<shoe.i;k++){
    int c=shoe.cards[k];rc+=int(c>=2&&c<=6)-int(c==1||c==10);
   }
  }
  stats[0].add(100,regular);stats[1].add(r,sel);stats[2].add(r,control);stats[3].add(r,round((sel-.3*naturals)*10)/10);
 }
#pragma omp critical
 {for(int i=0;i<4;i++){auto &a=stats[i];cout.precision(16);cout<<run<<" "<<i<<" "<<a.n<<" "<<a.obs<<" "<<a.profit<<" "<<a.loss<<" "<<a.low<<" "<<a.zero<<" "<<a.total<<" "<<a.squared<<endl;}}
}}
```
