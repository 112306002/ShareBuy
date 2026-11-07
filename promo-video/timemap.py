# new time -> original timeline time
P=[(0,0),(8,12),(17,26),(20.5,31),(24.2,35.0),(24.7,35.5),(27.5,35.5),(31.0,39.0)]
def to_orig(t):
    for (a,oa),(b,ob) in zip(P,P[1:]):
        if t<=b: return oa+(ob-oa)*(t-a)/(b-a)
    return P[-1][1]
def to_new(o):
    if o>35.5: return 27.5+(o-35.5)
    for (a,oa),(b,ob) in zip(P,P[1:]):
        if o<=ob and ob>oa: return a+(b-a)*(o-oa)/(ob-oa)
    return P[-1][0]
