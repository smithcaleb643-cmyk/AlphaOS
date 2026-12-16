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
