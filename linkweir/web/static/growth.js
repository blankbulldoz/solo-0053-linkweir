import {el, get, request} from './api.js';

export function hasCurves(result) {
  return Array.isArray(result.curves);
}

export function activeCurve(result, index) {
  return result.curves[Math.max(0, Math.min(index, result.curves.length - 1))];
}

const ORIGIN_LABEL = {
  snapshot: '拓扑原始速率',
  ladder: '增长阶梯调价',
  addition: '新增业务基线',
  addition_step: '新增业务阶梯调价',
};

export function originText(origin) {
  if (!origin) return '';
  const base = ORIGIN_LABEL[origin.kind] || origin.kind;
  if (origin.kind === 'snapshot') return `${base} · ${origin.rate} Mbps`;
  const parts = [base];
  if (origin.rule) parts.push(`规则 ${origin.rule}`);
  if (origin.request) parts.push(`原始请求 ${origin.request}`);
  if (origin.at != null) parts.push(`第 ${origin.at} 分钟生效`);
  if (origin.from_rate != null) parts.push(`${origin.from_rate} → ${origin.to_rate} Mbps`);
  else parts.push(`${origin.to_rate} Mbps`);
  return parts.join(' · ');
}

export function renderCurveSwitch(result, current, choose) {
  const host = get('curve-switch');
  host.replaceChildren(...result.curves.map((curve, index) => {
    const button = el('button', curve.name);
    button.type = 'button';
    button.setAttribute('aria-pressed', String(index === current));
    button.onclick = () => choose(index);
    return button;
  }));
}

export function renderExhaustion(curve) {
  const note = get('exhaust-note');
  const button = get('jump-exhaust');
  const hit = curve.first_exhaustion;
  button.disabled = !hit;
  if (!hit) {
    note.textContent = '全观察期未出现容量耗尽或维护停用阻断。';
    return;
  }
  const spans = hit.spans.map(span => {
    const who = span.cap === 0
      ? `停用，阻断 ${span.blocked.join('、') || '无在线业务'}`
      : `占满 ${span.used}/${span.cap}，承载 ${span.carried.join('、')}`;
    return `${span.span}（${who}）`;
  });
  note.textContent = `首个耗尽：第 ${hit.minute} 分钟 · ${spans.join('；')}`;
}

export async function runProbe(payload) {
  return request('probe', payload);
}
