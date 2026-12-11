from research import *

def describe(w,previous_core=False):
 if len(w)<6:return np.array([np.nan]*11+[len(w)],float)
 w=np.array(w,float);b=w[-6:];cl=b[:,3];moves=np.diff(cl);travel=np.abs(moves).sum();er=abs(cl[-1]-cl[0])/travel if travel else 0.;over=[]
 for p,q in zip(b,b[1:]):
  span=min(p[1]-p[2],q[1]-q[2]);inter=max(0,min(p[1],q[1])-max(p[2],q[2]));over.append(inter/span if span>0 else float(max(p[2],q[2])<=min(p[1],q[1])))
 nz=np.sign(moves[moves!=0]);flips=float(np.mean(nz[1:]!=nz[:-1])) if len(nz)>1 else 0.;flat=len(nz)<=2;overlap=float(np.mean(over));spans=b[:,1]-b[:,2];total=spans.sum();compression=(b[:,1].max()-b[:,2].min())/total if total else 0.;median=float(np.median(spans));slope=abs(np.mean(w[-20:,3])-np.mean(w[-21:-1,3]))/median if len(w)>=21 and median>0 else np.nan;core=er<.25 and overlap>=.6 and (flips>=.5 or flat)
 return np.array([er,overlap,flips,float(flat),compression,b[:,1].max(),b[:,2].min(),median,slope,float(core),float(previous_core),len(w)],float)

def escape(q,v,a):
 j=q['known_i'];k=q['signal_i'];z=q['side'];o,h,l,c,vol=a[j];ro,rh,rl,rc,rv=a[k];edge=v[5] if z==1 else v[6]
 return bool(z*(c-o)>0 and abs(c-o)>=.5*(h-l) and z*(c-edge)>=.25 and (min(ro,rc)>=edge and rc>edge if z==1 else max(ro,rc)<=edge and rc<edge))

def decision(q,c,v,a):
 mode=c.get('chop','none')
 if mode=='none':return True,'original_D02'
 if not np.isfinite(v[0]) or v[11]<6:return False,'chop_warmup_unavailable'
 er,ov,flip,flat,comp,hi,lo,med,slope,core,prev,n=v;thr=c.get('er',.25);oth=c.get('overlap',.6)
 if mode=='er':chop=er<thr
 elif mode=='two':chop=er<thr and ov>=oth
 elif mode=='persistent':chop=bool(core and prev)
 elif mode=='compression':chop=comp<.35 and er<thr and ov>=oth
 elif mode=='smaflat':chop=np.isfinite(slope) and slope<.05 and er<thr and ov>=oth
 else:chop=er<thr and ov>=oth and (flip>=.5 or flat)
 if not chop:return True,'directional_or_normal_pullback'
 if c.get('escape') and escape(q,v,a):return True,'clean_range_break_retest_escape'
 return False,'directionless_chop'
