import { useEffect, useState } from 'react';
import { Check, Lock, RefreshCw } from 'lucide-react';
import { EvaluationHeading } from './MetricsPanel';

type Modo = { id: string; rotulo: string; descricao: string; recall: number; tempo_s: number };
type Estado = { ativo: string; editavel: boolean; perfil: string; modos: Modo[] };

const api = `${import.meta.env.BASE_URL}api/v1/modo`;

/** Modo de resposta usado pelo chat e pelo /perguntar do Coleta FCTE. Trocar exige a senha de administrador. */
export function ModePanel({ active }: { active: boolean }) {
  const [estado, setEstado] = useState<Estado | null>(null);
  const [escolha, setEscolha] = useState('');
  const [senha, setSenha] = useState('');
  const [aviso, setAviso] = useState('');
  const [enviando, setEnviando] = useState(false);
  const [revisao, setRevisao] = useState(0);

  useEffect(() => {
    if (!active) return;
    let vivo = true;
    setAviso('');
    void fetch(api).then(async r => {
      if (!r.ok) throw new Error();
      const dados = await r.json() as Estado;
      if (vivo) { setEstado(dados); setEscolha(dados.ativo); }
    }).catch(() => { if (vivo) setAviso('Não foi possível consultar o modo atual. Confira o backend e tente de novo.'); });
    return () => { vivo = false; };
  }, [active, revisao]);

  const aplicar = async () => {
    setEnviando(true); setAviso('');
    try {
      const r = await fetch(api, { method: 'PUT', headers: { 'Content-Type': 'application/json', 'X-Admin-Senha': senha }, body: JSON.stringify({ modo: escolha }) });
      const dados = await r.json().catch(() => ({}));
      if (!r.ok) { setAviso(dados.detail || 'Não foi possível trocar o modo.'); return; }
      setEstado(dados as Estado); setSenha('');
      setAviso('Modo aplicado. As próximas perguntas do site e do Coleta FCTE já usam esta configuração.');
    } catch { setAviso('Sem conexão com o backend.'); } finally { setEnviando(false); }
  };

  const ativo = estado?.modos.find(m => m.id === estado.ativo);
  return <div className="evaluation-page" id="modo-panel" tabIndex={-1}>
    <EvaluationHeading title="Modo do RAG" description="Escolha como o RAG responde. Vale para este site e para as perguntas que o Coleta FCTE envia ao Grupo 09." />
    {!estado ? <p className="evaluation-notice" role="status">{aviso || 'Consultando o modo atual…'}{aviso && <button className="text-button" onClick={() => setRevisao(v => v + 1)}><RefreshCw size={16} />Tentar novamente</button>}</p> : <>
      <div className="report-context"><p><b>Em uso agora:</b> {ativo?.rotulo ?? 'configuração personalizada'}<br />Perfil {estado.perfil === 'full' ? 'completo' : 'leve'} · recall e tempo medidos no experimento de busca de 02/12/2026 (26 perguntas)</p></div>
      <fieldset className="mode-options" disabled={!estado.editavel || enviando}>
        <legend className="sr-only">Modos disponíveis</legend>
        {estado.modos.map(m => <label key={m.id} className="mode-option" data-checked={escolha === m.id || undefined}>
          <input type="radio" name="modo" value={m.id} checked={escolha === m.id} onChange={() => setEscolha(m.id)} />
          <span className="mode-text"><b>{m.rotulo}{m.id === estado.ativo && <small className="mode-badge"><Check size={13} />em uso</small>}</b><span>{m.descricao}</span></span>
          <span className="mode-numbers"><b>{m.recall}%</b><small>recall</small><b>{m.tempo_s.toFixed(1).replace('.', ',')} s</b><small>tempo médio</small></span>
        </label>)}
      </fieldset>
      {estado.editavel ? <form className="mode-apply" onSubmit={e => { e.preventDefault(); void aplicar(); }}>
        <label><Lock size={15} aria-hidden="true" /><span className="sr-only">Senha de administrador</span>
          <input type="password" autoComplete="current-password" placeholder="Senha de administrador" value={senha} onChange={e => setSenha(e.target.value)} required /></label>
        <button type="submit" className="text-button" disabled={enviando || !senha || escolha === estado.ativo}>{enviando ? 'Aplicando…' : 'Aplicar modo'}</button>
      </form> : <aside className="evaluation-notice"><strong>Somente leitura.</strong><p>A troca de modo só fica disponível no RAG completo com senha de administrador configurada no servidor.</p></aside>}
      {aviso && <p className="evaluation-notice" role="status">{aviso}</p>}
    </>}
  </div>;
}
