"""Amostras sintéticas e avaliação HTTP da issue 17."""
import argparse, csv, json, uuid, urllib.request, urllib.error
from pathlib import Path
from datetime import datetime, timezone

ROOT = Path(__file__).resolve().parent
QUESTION = 'Quais aulas tenho na quarta e onde ficam as salas?'
CASES = [
    ('grade_texto.pdf', 'application/pdf'),
    ('grade_visual_compactado.pdf', 'application/pdf'),
    ('print_completo.png', 'image/png'),
    ('print_incompleto.png', 'image/png')
]

def norm(s):
    import unicodedata
    return ' '.join(unicodedata.normalize('NFC', str(s or '')).upper().split())

def avaliar(data, parcial):
    ref=json.loads((ROOT/'gabarito.json').read_text(encoding='utf-8'))
    grade=data['grade']; turmas=grade['turmas']; fields=[grade.get('semestre')==ref['semestre']]; locations=[]; pend=[]
    for row in ref['turmas']:
        matches=[t for t in turmas if t.get('codigoComponente')==row['codigoComponente']]
        t=matches[0] if len(matches)==1 else {}
        for k in ('codigoComponente','nomeComponente','cargaHoraria','turma','localTextoOriginal','situacaoOriginal'):
            fields.append(bool(t) and norm(t.get(k))==norm(row[k]))
        if not parcial:
            fields.append(bool(t) and sorted((e['dia'],e['inicio'],e['fim']) for e in t.get('encontros',[]))==sorted((e['dia'],e['inicio'],e['fim']) for e in row['encontros']))
        codes={p.get('codigo') for p in t.get('pendencias',[])}
        pend.append('situacao_aguardando_processamento' in codes)
        if parcial: pend.append(bool(t) and not t.get('encontros'))
        if row['codigoComponente']=='FGA0244' and not parcial: pend.append('locais_sem_vinculo_com_encontros' in codes)
        for loc in row['localTextoOriginal'].split(' / '):
            # Structural evidence only; correctness of building/floor requires manual source review.
            locations.append(any(norm(l.get('textoOriginal'))==norm(loc) and l.get('predio') and all(l.get('fonte',{}).get(k) for k in ('identificador','titulo','versaoFonte')) for l in t.get('localizacoes',[])))
    if parcial: pend.append(any(p.get('codigo')=='tabela_ausente' and 'grade semanal' in p.get('mensagem','').lower() for p in grade.get('pendencias',[])))
    return [sum(fields),len(fields),sum(locations),len(locations),sum(pend),len(pend),len(turmas),data.get('respostaStatus'),grade.get('origem')]

def executar(base):
    out=ROOT/'evidencias'/datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ'); out.mkdir(parents=True)
    with (out/'resultados.csv').open('w',newline='',encoding='utf-8') as f:
        w=csv.writer(f); w.writerow(['caso','status_http','campos_acertos','campos_total','locais_com_fonte_acertos','locais_total','pendencias_acertos','pendencias_total','turmas_retornadas','resposta_status','origem','erro'])
        for nome,mime in CASES:
            try:
                boundary=uuid.uuid4().hex; arquivo=(ROOT/'amostras'/nome).read_bytes()
                body=(f'--{boundary}\r\nContent-Disposition: form-data; name="pergunta"\r\n\r\n{QUESTION}\r\n--{boundary}\r\nContent-Disposition: form-data; name="arquivo"; filename="{nome}"\r\nContent-Type: {mime}\r\n\r\n').encode()+arquivo+f'\r\n--{boundary}--\r\n'.encode()
                req=urllib.request.Request(base.rstrip('/')+'/api/v1/grade/consultar',data=body,headers={'Content-Type':f'multipart/form-data; boundary={boundary}'})
                with urllib.request.urlopen(req,timeout=300) as response: status=response.status; data=json.load(response)
                (out/(nome+'.json')).write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf-8')
                w.writerow([nome,status,*avaliar(data,'incompleto' in nome),''])
            except Exception as exc:
                status=exc.code if isinstance(exc,urllib.error.HTTPError) else ''
                w.writerow([nome,status,*(['']*9),str(exc)])
            f.flush()
    print(out)

if __name__=='__main__':
    parser=argparse.ArgumentParser(); parser.add_argument('--executar',action='store_true'); parser.add_argument('--base',default='http://127.0.0.1:8001'); args=parser.parse_args()
    if args.executar: executar(args.base)
    if not args.executar: parser.print_help()
