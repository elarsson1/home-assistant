"""Calibrate the simulator's RoomModel thermal parameters against field data.

Replays the RoomModel's floor/room equations (simulator.py, RoomModel.step)
with the measured radiant calling state and outdoor temperature, and fits
the parameters by Nelder-Mead (pure Python; numpy/scipy not needed).  Adds an
optional building-mass node, a constant gain, a daytime solar term and a
floor-probe bias, to test structure as well as values.

Usage:
    FIX="0=1.6667,1=20,2=6,4=0" python3 calibrate_room.py <data_dir> START END FREE [--trace]

START/END are ISO times with offset (pick a window with the heat pump off).
FREE lists the parameters to fit, as hex digits indexing `names` below;
FIX pins others (index=value).  Room error is against the AirGradient
anchored into the Tekmar frame (field_eval.anchored_true_temp); floor error
counts only what lies outside the 1 F reading resolution.
See docs/heat_stage_sim_calibration_2026-12-05.md.
"""
import sys, math, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import field_eval as F
d,A,B,free=sys.argv[1:5]
E=lambda e:F.load(d,e)
tek=F.Series(E('sensor.living_room_radiant_temperature')); ag=F.interp_series(E('sensor.i_9psl_temperature'))
ftemp=F.Series(E('sensor.living_room_radiant_floor_temperature'))
out=F.interp_series(E('sensor.gw3000b_outdoor_temperature'))
call=F.Series(E('climate.living_room_radiant'),'hvac_action',numeric=False)
t0=int(F.parse_ts(A)); t1=int(F.parse_ts(B)); ts=list(range(t0,t1,60))
tr,_=F.anchored_true_temp(tek,ag,ts); to=F.interp_at(out,ts)
calling=[call.at(t)=='heating' for t in ts]; fr=[ftemp.at(t) for t in ts]
hours=[((t-5*3600)%86400)/3600 for t in ts]
names=['k_fr','Cf','Cr','s2f','gains','f0','solar','Cm','h_m','m0','probe']
#        0      1    2    3     4      5     6      7     8     9    10
base=[1/0.6, 20.0, 6.0, 0.7, 0.0, 0.0, 0.0, 1e9, 0.0, 0.0, 0.0]
for kv in filter(None,os.environ.get('FIX','').split(',')):
    k,v=kv.split('='); base[int(k)]=float(v)
def run(p, ret=False):
    k,Cf,Cr,s2f,g,f0,sol,Cm,hm,m0,pb=p
    Tf=fr[0]+f0; Tr=tr[0]; Tm=tr[0]+m0; fh=0; boost=0; cc=0; se_r=se_f=0; n=0; tr_=[]
    a=1-math.exp(-1/4)
    for i in range(len(ts)):
        c=calling[i]; cc=cc+1 if c else 0
        if cc>15: boost=min(boost+0.3,30)
        elif not c: boost=max(boost-1.0,0)
        supply=min(140,100+(70-to[i])+boost)
        fh+=((s2f*(supply-Tf) if c else 0.0)-fh)*a
        h=hours[i]; S=sol*math.sin(math.pi*(h-7)/10) if 7<=h<=17 else 0.0
        q_m=hm*(Tr-Tm)
        Tf+=(fh-k*(Tf-Tr))/Cf/60
        Tr+=(k*(Tf-Tr)-(Tr-to[i])-q_m+g+S)/Cr/60
        Tm+=q_m/Cm/60
        probe=Tf+pb*fh/10
        if tr[i] is not None:
            se_r+=(Tr-tr[i])**2; ef=max(0,abs(probe-fr[i])-0.5); se_f+=ef*ef; n+=1
        if ret: tr_.append((Tr,probe,Tm))
    return tr_ if ret else (math.sqrt(se_r/n), math.sqrt(se_f/n))
def ok(p): return p[0]>0.05 and p[1]>1 and p[2]>0.3 and p[3]>=0 and p[7]>1 and p[8]>=0 and p[6]>=0
def cost(p):
    if not ok(p): return 1e9
    r,f=run(p); return r+0.5*f
def nm(f,x0,steps,iters):
    n=len(x0); pts=[x0]+[[x0[j]+(steps[j] if j==i else 0) for j in range(n)] for i in range(n)]
    vals=[f(p) for p in pts]
    for _ in range(iters):
        o=sorted(range(n+1),key=lambda i:vals[i]); pts=[pts[i] for i in o]; vals=[vals[i] for i in o]
        c=[sum(p[j] for p in pts[:-1])/n for j in range(n)]
        xr=[c[j]+(c[j]-pts[-1][j]) for j in range(n)]; fr_=f(xr)
        if fr_<vals[0]:
            xe=[c[j]+2*(c[j]-pts[-1][j]) for j in range(n)]; fe=f(xe)
            pts[-1],vals[-1]=(xe,fe) if fe<fr_ else (xr,fr_)
        elif fr_<vals[-2]: pts[-1],vals[-1]=xr,fr_
        else:
            xc=[c[j]+0.5*(pts[-1][j]-c[j]) for j in range(n)]; fc=f(xc)
            if fc<vals[-1]: pts[-1],vals[-1]=xc,fc
            else:
                pts=[pts[0]]+[[pts[0][j]+0.5*(p[j]-pts[0][j]) for j in range(n)] for p in pts[1:]]
                vals=[vals[0]]+[f(p) for p in pts[1:]]
    i=min(range(n+1),key=lambda i:vals[i]); return pts[i],vals[i]
idx=[int(c,16) for c in free]  # hex digits
init=dict(zip(range(11),[1.67,20,6,0.7,1,0,2,60,3,1,1]))
p0=list(base)
for i in idx:
    if base[i] in (0.0,1e9): p0[i]=init[i]
steps=[0.3,5,2,0.2,1,0.5,1,20,1,0.5,0.5]
def sub(x):
    p=list(p0)
    for i,v in zip(idx,x): p[i]=v
    return p
x=[p0[i] for i in idx]
for sc,it in [(1,800),(0.3,800),(0.1,600)]:
    x,v=nm(lambda x:cost(sub(x)),x,[steps[i]*sc for i in idx],it)
p=sub(x); r,f=run(p)
print(f"[{free}] room RMSE {r:.3f}  floor excess {f:.3f} | "+" ".join(f"{names[i]}={p[i]:.3g}" for i in range(11) if i in idx or i<5))
print(f"   floor tau {p[1]/p[0]:.1f} h, room tau {p[2]/(p[0]+1+p[8]):.2f} h, mass tau {p[7]/p[8] if p[8] else float('inf'):.1f} h, k=1/k_fr {1/p[0]:.2f}")
if '--trace' in sys.argv:
    tt=run(p,True)
    for i in range(0,len(ts),180): print(f"  {F.fmt(ts[i])} out{to[i]:5.1f} room {tr[i]:6.2f} model {tt[i][0]:6.2f} | floor {fr[i]:3.0f} model {tt[i][1]:5.1f} | mass {tt[i][2]:5.1f}")
