"""raw NX readings (out/*.json) + 3D parts -> references.json, all in the part's own coordinates."""
import json, math, re, sys, glob, os, collections
sys.path.insert(0, r'C:\project\nx_3d_2d\PrtTo2D\backend')
import cad, tolerances
from decimal import Decimal, ROUND_HALF_EVEN
dot=lambda a,b: sum(i*j for i,j in zip(a,b))
SXPATH={'3050':[[(73.51,512.58),(92.4,512.58),(92.4,495.53),(120.1,495.53),(120.1,480.34),(144.5,480.34),(144.5,481.02),(182.89,481.02),(182.89,475.11),(227.55,475.11),(227.55,493.62),(260.63,493.62),(260.63,496.62),(287.19,496.62),(287.19,459.1),(304.03,459.1)],None,None],'5058':[[(127.31,472.19),(202.24,472.19)]]}
def clean(t): return re.sub(r'<\$s>|\$s','°',re.sub(r'<[^$][^>]*>','',t)).replace('X 45','×45').replace('X45','×45').strip()
out=[]; bad=[]
for k in ['3050','3051','3053','3054','3055','3056','5053','5054','5058']:
    d=json.load(open(f'out/36048581-pm-a-{k}-a00_dwg.prt.json',encoding='utf8')); e=json.load(open(f'out/36048581-pm-a-{k}-a00_dwg.prt.2.json',encoding='utf8'))
    c=e['comps'][1]; t=c['t']; M=[c['m'][:3],c['m'][3:6],c['m'][6:]]
    comps,parts,_=cad.load_parts(rf'{sys.argv[1]}\36048581-pm-a-{k}-a00.prt',dict(tolerances.PALETTE)); comp=cad.from_parts(parts)['comps'][0]; assert comp['align'] is None
    bb=cad.bbox(comp['solid'])
    ref=dict(name=f'36048581-pm-a-{k}-a00',faces=len(comp['faces']),lo=[round(x,5) for x in bb[:3]],hi=[round(x,5) for x in bb[3:]],views=[],dims=[],labels=[])
    V={}; sx=0; let=iter('DEFGHJK')
    for v in d['sheets'][0]['views']:
        X,Y=v['m'][:3],v['m'][3:]; s=v['scale']; o=v['o']
        X2,Y2=[[round(dot(a,m),9)+0.0 for m in M] for a in (X,Y)]
        o2=[round(o[0]+s*dot(X,t),4),round(o[1]+s*dot(Y,t),4)]
        kind={'Top':'main','ORTHO':'main','Isometric':'iso','SX':'section','DETAIL':'detail'}[v['name'].split('@')[0]]
        r=dict(kind=kind,x=X2,y=Y2,s=s,o=o2,box=[round(b,2) for b in v['b']])
        if kind=='section': r['letter']='ABC'[sx]; r['cut']=SXPATH[k][sx]; sx+=1
        if kind=='detail': r['letter']=next(let)
        V[v['name']]=(len(ref['views']),X,Y,s,o,o2); ref['views'].append(r)
    top=V[d['sheets'][0]['views'][0]['name']]
    for v in ref['views']:
        if v['kind']=='section':
            if v['cut'] is None: v['cut']={'B':[(79.5,449.6),(307.4,449.6)],'C':'C'}[v['letter']]
            if v['cut']=='C': v['cut']=[(CX,380.0),(CX,547.0)] if (CX:=float(sys.argv[2])) else None
            v['cut']=[[round((x-top[5][0])/top[3],3),round((y-top[5][1])/top[3],3)] for x,y in v['cut']]; v['parent']=0
    for q,b in zip(d['dims'],e['box']):
        ty=q['type'].replace('Dimension','')
        if ty=='OrdinateOrigin' : continue
        assert q['blank'] is False
        a=[z for z in q['assoc'] if z.get('obj') not in (None,'NoneType') and 'Margin' not in z['obj']]
        vn=a[-1]['view']; i,X,Y,s,o,o2=V[vn]
        P=[]
        for z in a:
            if z['obj']=='CenterMark': P.append([(z['pt'][0]-o2[0])/s,(z['pt'][1]-o2[1])/s])
            elif z['view']!=vn: P.append([dot(X,z['pt'])-dot(X,t),dot(Y,z['pt'])-dot(Y,t)])
            else: P.append([dot(X,z['pt'])-dot(X,t),dot(Y,z['pt'])-dot(Y,t)])
        P=[[round(u,4)+0.0 for u in p] for p in P]; size=q['size']; txt=q['text'][0][0]; app=q['app']
        dec=len(txt.replace('<$s>','').partition('.')[2])
        got=str(Decimal(str(round(size,7))).quantize(Decimal(1).scaleb(-dec),ROUND_HALF_EVEN))
        if got!=clean(txt).rstrip('°'): bad.append((k,ty,size,txt,got))
        kd={'HorizontalOrdinate':'ord','VerticalOrdinate':'ord','Radius':'rad','Chamfer':'cha','MinorAngular':'ang','Diameter':'dia'}.get(ty,'lin')
        ax=None
        if kd in('ord','lin'):
            D=[abs(P[1][j]-P[0][j]) for j in (0,1)]
            pref={'H':0,'V':1}.get(ty[0]) if ty[0] in 'HV' else None
            cand=[j for j in ([pref] if pref is not None else [0,1]) if abs(D[j]-size)<2e-3]
            if not cand: bad.append((k,ty,'no axis',size,P,D)); continue
            ax=cand[0]
        (ux,uy,_),L,H=b['b']
        if kd=='ord': rot=90 if ty[0]=='H' else 0
        else: rot=round(math.degrees(math.atan2(-(ux-q['at'][0]),uy-q['at'][1]))) if H else 0
        r=math.radians(rot); cx=ux+L/2*math.cos(r)+H/2*math.sin(r); cy=uy+L/2*math.sin(r)-H/2*math.cos(r)
        if kd=='ang' or kd!='ord' and math.hypot(ux-q['at'][0],uy-q['at'][1])>1.2*H: cx,cy=q['at'][:2]; rot=round(math.degrees(math.atan2(uy-cy,ux-cx)+math.atan2(H,L)))-180; rot=(rot+90)%180-90; rot=rot if kd=='ang' else 90 if abs(rot)>45 else 0   # NX keeps the middle of an angle's text
        rec=dict(v=i,k=kd,p=P,val=round(size,5),dec=dec,at=[round(cx,2),round(cy,2)],rot=rot)
        if ax is not None: rec['ax']=ax
        if q['tol'] in('5','6'): rec['tol']=[q['up'],0] if q['tol']=='5' else [0,q['lo']]
        elif q['tol']=='13': rec['ref']=1
        elif q['tol']!='0': bad.append((k,'tol',q['tol']))
        if ty=='Cylindrical': rec['dia']=1
        if any(z['obj'] in('CenterMark','Centerline2d') for z in a): rec['cen']=1
        for key,f in(('pre','b'),('post','a'),('below','l')):
            s_=' '.join(clean(x) for x in app[f] if clean(x)); 
            if s_: rec[key]=s_
        assert not any(app['u']), app
        ref['dims'].append(rec)
    for n,b in zip(d['labels'],e['labels']):
        assert n['t']==b['t']
        if n['t']==['R']: continue
        leads=[]
        for ob,vn,pt in b['lead']:
            if vn in V: i,X,Y,s,o,o2=V[vn]; leads.append([i,round(dot(X,pt)-dot(X,t),3),round(dot(Y,pt)-dot(Y,t),3)])
            else: i=0; o2,s=top[5],top[3]; leads.append([0,round((pt[0]-o2[0])/s,3),round((pt[1]-o2[1])/s,3)])
        ref['labels'].append(dict(t=[' '.join(x.split()) for x in n['t']],at=[round(x,2) for x in n['at'][:2]],leads=leads))
    out.append(ref); print(k,len(ref['dims']),collections.Counter(x['k'] for x in ref['dims']),collections.Counter(x['rot'] for x in ref['dims']),len(ref['labels']))
print('BAD',len(bad)); [print(' ',b) for b in bad]
json.dump(out,open('references.json','w',encoding='utf8'),ensure_ascii=False,separators=(',',':'))
print(os.path.getsize('references.json'))
