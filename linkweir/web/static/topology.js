const colours = {open: '#81958b', route: '#238557', limit: '#ac632e', down: '#b94b3e'};

function geometry(snapshot, width, height) {
  const insetX = Math.min(width * .06, 43);
  const insetY = 21;
  return new Map(snapshot.sites.map(site => [site.id, {
    x: insetX + (width - insetX * 2) * site.x / 100,
    y: insetY + (height - insetY * 2) * site.y / 100,
  }]));
}

function stroke(ctx, a, b, offset, color, emphasized, down) {
  const length = Math.hypot(b.x - a.x, b.y - a.y);
  if (length < 12) return;
  const dx = (b.x - a.x) / length;
  const dy = (b.y - a.y) / length;
  const sx = a.x + dx * 8 - dy * offset;
  const sy = a.y + dy * 8 + dx * offset;
  const tx = b.x - dx * 10 - dy * offset;
  const ty = b.y - dy * 10 + dx * offset;
  ctx.strokeStyle = ctx.fillStyle = color;
  ctx.lineWidth = emphasized ? 3.8 : 1.65;
  ctx.setLineDash(down ? [5, 4] : []);
  ctx.beginPath(); ctx.moveTo(sx, sy); ctx.lineTo(tx, ty); ctx.stroke();
  ctx.setLineDash([]);
  ctx.beginPath(); ctx.moveTo(tx, ty);
  ctx.lineTo(tx - dx * 7 - dy * 3.5, ty - dy * 7 + dx * 3.5);
  ctx.lineTo(tx - dx * 7 + dy * 3.5, ty - dy * 7 - dx * 3.5);
  ctx.fill();
}

export function paint(canvas, snapshot, links, path) {
  const {width, height} = canvas.getBoundingClientRect();
  if (!width || !height) return;
  const ratio = window.devicePixelRatio || 1;
  canvas.width = Math.round(width * ratio); canvas.height = Math.round(height * ratio);
  const ctx = canvas.getContext('2d');
  ctx.scale(ratio, ratio);
  const points = geometry(snapshot, width, height);
  const selected = new Set(path);
  const pairs = new Map();
  for (const edge of snapshot.spans) {
    const key = [edge.source, edge.target].sort().join('/');
    if (!pairs.has(key)) pairs.set(key, []);
    pairs.get(key).push(edge);
  }
  for (const edges of pairs.values()) {
    edges.forEach((edge, i) => {
      const active = selected.has(edge.id);
      const cap = links[edge.id].cap;
      const colour = cap === 0 ? colours.down : active ? colours.route : cap < edge.capacity ? colours.limit : colours.open;
      const offset = (i - (edges.length - 1) / 2) * 8 * (edge.source < edge.target ? 1 : -1);
      stroke(ctx, points.get(edge.source), points.get(edge.target), offset, colour, active, cap === 0);
    });
  }
  ctx.font = '600 12px system-ui, sans-serif';
  ctx.textAlign = 'center';
  for (const site of snapshot.sites) {
    const {x, y} = points.get(site.id);
    ctx.beginPath(); ctx.arc(x, y, 6, 0, Math.PI * 2);
    ctx.strokeStyle = '#2a6550'; ctx.fillStyle = '#fbfff8'; ctx.lineWidth = 2;
    ctx.fill(); ctx.stroke();
    const w = Math.min(ctx.measureText(site.name).width, 96);
    const labelX = Math.max(w / 2 + 4, Math.min(width - w / 2 - 4, x));
    const labelY = y + (y > height - 30 ? -12 : 23);
    ctx.fillStyle = '#f1f6ef'; ctx.fillRect(labelX - w / 2 - 3, labelY - 12, w + 6, 16);
    ctx.fillStyle = '#213e32'; ctx.fillText(site.name, labelX, labelY, 96);
  }
}
