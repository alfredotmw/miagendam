// Obra social por fecha: aparece debajo del campo "Obra social" cuando se cambia.
// Uso: const cob = Cobertura({ caja, os, afiliado, token, alCambiar }); cob.cargar(paciente, fecha); cob.datos()
(function () {
    const hoyISO = () => { const t = new Date(); return t.getFullYear() + '-' + String(t.getMonth() + 1).padStart(2, '0') + '-' + String(t.getDate()).padStart(2, '0'); };
    const dmy = iso => iso ? iso.slice(0, 10).split('-').reverse().join('/') : '';
    const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const norm = s => (s || '').trim().toUpperCase();

    const css = document.createElement('style');
    css.textContent = `
    .cob-caja{margin-top:.6rem;border:1px solid #f6ad55;background:#fffaf0;border-radius:8px;padding:.75rem .85rem;font-size:.9rem;color:#2d3748;text-transform:none}
    .cob-caja b{font-weight:600}
    .cob-op{display:flex!important;gap:.5rem;align-items:flex-start;margin:.45rem 0 0!important;font-weight:400!important;cursor:pointer;line-height:1.35}
    .cob-op input[type=radio]{width:auto!important;margin:.2rem 0 0;flex:none}
    .cob-op input[type=date]{width:auto!important;display:inline-block;padding:.25rem .45rem!important;margin:0 .15rem;border:1px solid #cbd5e0;border-radius:6px;font:inherit}
    .cob-nota{color:#4a5568;font-size:.84rem;margin:.55rem 0 0}
    .cob-alerta{color:#9c4221;font-size:.86rem;margin:.55rem 0 0;font-weight:600}
    .cob-hist{margin-top:.6rem;font-size:.86rem;color:#4a5568;border-left:3px solid #cbd5e0;padding:.1rem 0 .1rem .7rem}
    .cob-hist div{margin:.2rem 0}
    .cob-hist button{background:none;border:0;color:#2b6cb0;text-decoration:underline;cursor:pointer;font:inherit;padding:.2rem .3rem}
    .cob-hist .cob-actual{color:#1a202c;font-weight:600}`;
    document.head.appendChild(css);

    window.Cobertura = function ({ caja, os, afiliado, token, alCambiar }) {
        const cambio = document.createElement('div'), hist = document.createElement('div');
        caja.append(cambio, hist);
        let pac = null, original = '', afOriginal = '', ref = null, n = 0;
        const nombre = 'cob_' + Math.random().toString(36).slice(2);

        const rige = f => {
            const filas = (pac && pac.coberturas_vigentes) || [];
            const v = filas.filter(c => !c.desde || c.desde <= f);
            return filas.length ? (v[v.length - 1] || filas[0]) : null;
        };
        const cambiada = () => !!(pac && original && norm(os.value) && norm(os.value) !== norm(original));
        const modo = () => (cambio.querySelector('input[type=radio]:checked') || {}).value;
        const fecha = () => (cambio.querySelector('input[type=date]') || {}).value;

        async function pintarImpacto() {
            const el = cambio.querySelector('.cob-impacto'), f = fecha(), yo = ++n;
            if (!el) return;
            el.innerHTML = '';
            if (modo() !== 'fecha' || !f) return;
            try {
                const r = await fetch(`/pacientes/${pac.id}/coberturas/impacto?desde=${f}`, { headers: { 'Authorization': `Bearer ${token}` } });
                if (!r.ok || yo !== n) return;
                const d = await r.json();
                let h = '';
                if (d.turnos) h += `<div class="cob-nota">${d.turnos} turno${d.turnos > 1 ? 's' : ''} desde el ${dmy(f)} pasa${d.turnos > 1 ? 'n' : ''} a ${esc(norm(os.value))}.</div>`;
                if (d.con_autorizacion) h += `<div class="cob-alerta">${d.con_autorizacion} ya tiene${d.con_autorizacion > 1 ? 'n' : ''} autorización de ${esc(original)}: queda${d.con_autorizacion > 1 ? 'n' : ''} en Autorizaciones para volver a autorizar.</div>`;
                if (d.sesiones_rt_en_curso) h += `<div class="cob-nota">El tratamiento de radioterapia ya empezado se factura entero a ${esc(original)}.</div>`;
                el.innerHTML = h;
            } catch (e) { /* el aviso es informativo */ }
        }

        function pintarCambio() {
            if (!cambiada()) { cambio.innerHTML = ''; n++; return; }
            if (!cambio.querySelector('.cob-caja')) {
                const def = ref && ref < hoyISO() ? ref : hoyISO();
                cambio.innerHTML = `<div class="cob-caja" role="group" aria-label="Cambio de obra social">
                    <b class="cob-tit"></b>
                    <label class="cob-op"><input type="radio" name="${nombre}" value="fecha" checked>
                        <span>Cambió a partir del <input type="date" value="${def}" aria-label="Fecha desde la que rige la obra social nueva"><br>Lo anterior a esa fecha queda con ${esc(original)}.</span></label>
                    <label class="cob-op"><input type="radio" name="${nombre}" value="correccion">
                        <span>Estaba mal cargada: corregir también lo que ya se hizo.</span></label>
                    <div class="cob-impacto"></div></div>`;
                cambio.querySelectorAll('input').forEach(i => i.addEventListener('change', () => { if (i.type === 'date') cambio.querySelector('input[value=fecha]').checked = true; pintarImpacto(); }));
            }
            cambio.querySelector('.cob-tit').textContent = `${original} → ${norm(os.value)}`;
            pintarImpacto();
        }

        async function accion(url, opts) {
            const r = await fetch(url, { ...opts, headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${token}` } });
            const d = await r.json().catch(() => ({}));
            if (!r.ok) return alert(typeof d.detail === 'string' ? d.detail : 'No se pudo guardar el cambio.');
            cargar(d, ref);
            if (alCambiar) alCambiar(d);
        }

        function pintarHistorial() {
            const filas = (pac && pac.coberturas_vigentes) || [];
            if (filas.length < 2) { hist.innerHTML = ''; return; }
            const act = rige(hoyISO());
            hist.innerHTML = '<div class="cob-hist">' + filas.map((c, i) => {
                const sig = filas[i + 1], nom = esc(c.obra_social ? c.obra_social.nombre : 'Sin obra social');
                const per = !c.desde ? `antes del ${dmy(sig.desde)}` : `desde el ${dmy(c.desde)}` + (sig ? ` y antes del ${dmy(sig.desde)}` : '');
                const bot = (!sig && c.desde) ? ` <button type="button" data-a="fecha">Cambiar fecha</button><button type="button" data-a="anular">Anular cambio</button>` : '';
                return `<div class="${c === act ? 'cob-actual' : ''}">${nom} · ${per}${c.desde > hoyISO() ? ' (programada)' : ''}${bot}</div>`;
            }).join('') + '</div>';
            const u = filas[filas.length - 1], base = `/pacientes/${pac.id}/coberturas/${u.id}`;
            const bF = hist.querySelector('[data-a=fecha]'), bA = hist.querySelector('[data-a=anular]');
            if (bF) bF.onclick = () => {
                const linea = bF.parentElement;
                linea.innerHTML = `${esc(u.obra_social ? u.obra_social.nombre : '')} · desde el <input type="date" value="${u.desde}" aria-label="Nueva fecha del cambio"> <button type="button">Guardar fecha</button><button type="button">Cancelar</button>`;
                const [g, c] = linea.querySelectorAll('button');
                g.onclick = () => { const v = linea.querySelector('input').value; if (v) accion(base, { method: 'PUT', body: JSON.stringify({ desde: v }) }); };
                c.onclick = pintarHistorial;
            };
            if (bA) bA.onclick = () => {
                const prev = filas[filas.length - 2];
                if (confirm(`¿Anular el cambio a ${u.obra_social ? u.obra_social.nombre : ''}?\nEl paciente vuelve a ${prev.obra_social ? prev.obra_social.nombre : 'la anterior'} en todos los turnos desde el ${dmy(u.desde)}.`)) accion(base + '/anular', { method: 'POST' });
            };
        }

        // fechaRef: fecha del turno que se está dando (o null: hoy). Muestra la obra social que rige ese día.
        function cargar(p, fechaRef) {
            pac = p; ref = fechaRef || null;
            const c = p ? rige(ref || hoyISO()) : null;
            original = p ? ((c ? c.obra_social : p.obra_social) || {}).nombre || '' : '';
            afOriginal = (p ? (c ? c.nro_afiliado : p.nro_afiliado) : '') || '';
            if (p) { os.value = original; if (afiliado) { afiliado.value = afOriginal; afiliado.dataset.original = afOriginal; afiliado.dataset.os = original; } }
            cambio.innerHTML = ''; n++;
            pintarHistorial();
        }

        os.addEventListener('input', pintarCambio);
        os.addEventListener('change', pintarCambio);

        return {
            cargar, cambiada, original: () => original,
            // Si cambia la fecha del turno y nadie tocó la obra social, pone la que rige ese día.
            fechaTurno(f) {
                if (!pac || !f) return false;
                if (cambiada() || (afiliado && norm(afiliado.value) !== norm(afOriginal))) { ref = f; return false; }
                const antes = original;
                cargar(pac, f);
                return antes !== original;
            },
            // Qué falta completar, o null si está bien.
            error() { return cambiada() && modo() === 'fecha' && !fecha() ? 'Indicá desde qué fecha cambió la obra social.' : null; },
            // Lo que se agrega al guardar el paciente.
            datos() {
                const d = {};
                if (ref) d.obra_social_referencia = ref;
                if (cambiada()) { if (modo() === 'correccion') d.obra_social_correccion = true; else d.obra_social_desde = fecha(); }
                return d;
            },
        };
    };
})();
