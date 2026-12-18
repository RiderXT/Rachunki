import re,sys
FILES={'system':'system/web/index.html','instalacje':'instalacje/web/index.html','nadzor':'nadzor/web/index.html','tankowania':'tankowania/web/index.html','rachunki':'domowe-rachunki/app/static/index.html'}
dock=open('_dock/dock.html').read()
for app,f in FILES.items():
    s=open(f).read()
    s=re.sub(r'<!--DOCK-START-->.*?<!--DOCK-END-->','',s,flags=re.S)
    block=dock.replace('<script id="dock-js">','<script id="dock-js" data-app="%s">'%app)
    i=s.rindex('</body>')
    s=s[:i]+block+s[i:]
    open(f,'w').write(s)
    print('ok',f)
