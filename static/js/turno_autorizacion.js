// Agendas: estado de la autorización de cada turno y carga o corrección sin salir de la agenda.
// Reutiliza la pantalla Autorizaciones (autorizaciones.html?turno=ID) dentro de una ventana.
(function () {
    const css = document.createElement('style');
    css.textContent = `
    .ta-btn{font-weight:600;white-space:nowrap;border:1px solid transparent}
    .ta-fila{margin-top:8px;padding:5px 9px;border-radius:6px;font-size:.76rem;line-height:1.25;white-space:normal;text-align:left;cursor:pointer;max-width:130px}
    .ta-btn.sin_cargar{background:#fed7d7;color:#9b2c2c;border-color:#feb2b2}
    .ta-btn.pendiente{background:#feebc8;color:#7b341e;border-color:#fbd38d}
    .ta-btn.autorizada{background:#e6fffa;color:#22543d;border-color:#9ae6b4}
    #ta-modal .modal-content{max-width:860px;width:94%;padding:1.25rem}
    #ta-modal iframe{width:100%;height:min(62vh,560px);border:0;display:block}`;
    document.head.appendChild(css);
    const TXT = { sin_cargar: 'Cargar autorización', pendiente: 'Autorización pendiente', autorizada: 'Autorizada' };
    const TIT = { sin_cargar: 'Todavía no tiene autorización: cargala', pendiente: 'Cargá el n° cuando la obra social autorice', autorizada: 'Ver o corregir la autorización' };
    const puede = () => ['ADMIN', 'RECEPCION'].includes(String((window.currentUser || {}).role || '').toUpperCase());

    let espera = null, intentos = 0;
    async function pintar() {
        const btns = [...document.querySelectorAll('.ta-btn[data-turno]')];
        const ids = [...new Set(btns.map(b => b.dataset.turno))];
        if (!ids.length) return;
        if (!window.currentUser) { clearTimeout(espera); if (intentos++ < 20) espera = setTimeout(pintar, 300); return; }   // todavía carga el usuario
        if (!puede()) return;
        try {
            const r = await fetch('/turnos/autorizaciones/estado?ids=' + ids.join(','), { headers: { 'Authorization': `Bearer ${localStorage.getItem('token')}` } });
            if (!r.ok) return;
            const d = await r.json();
            btns.forEach(b => {
                const e = d[b.dataset.turno];
                b.classList.remove('sin_cargar', 'pendiente', 'autorizada');
                b.style.display = e ? (b.classList.contains('ta-fila') ? 'block' : '') : 'none';
                if (e) { b.classList.add(e); b.textContent = TXT[e]; b.title = TIT[e]; }
            });
        } catch (e) { /* la agenda funciona igual sin este dato */ }
    }

    function modal() {
        let m = document.getElementById('ta-modal');
        if (m) return m;
        m = document.createElement('div');
        m.id = 'ta-modal'; m.className = 'modal';
        m.innerHTML = `<div class="modal-content" role="dialog" aria-modal="true" aria-label="Autorización de la obra social">
            <div class="modal-header"><h3>Autorización de la obra social</h3><button type="button" class="close-modal" aria-label="Cerrar" style="background:none;border:0">&times;</button></div>
            <iframe title="Autorización del turno"></iframe></div>`;
        document.body.appendChild(m);
        m.querySelector('.close-modal').onclick = cerrar;
        m.addEventListener('click', ev => { if (ev.target === m) cerrar(); });
        document.addEventListener('keydown', ev => { if (ev.key === 'Escape' && m.style.display === 'flex') cerrar(); });
        return m;
    }
    function abrir(id) {
        const m = modal();
        m.querySelector('iframe').src = '/static/autorizaciones.html?turno=' + id;
        m.style.display = 'flex';
    }
    function cerrar() {
        const m = modal();
        m.style.display = 'none';
        m.querySelector('iframe').src = 'about:blank';
        pintar();
    }
    window.addEventListener('message', ev => { if (ev.origin === location.origin && ev.data && ev.data.tipo === 'autorizacion-guardada') pintar(); });

    // La agenda se vuelve a dibujar al cambiar de día o de turno: se completa el estado cada vez.
    let t = null;
    new MutationObserver(ms => {
        if (ms.some(m => [...m.addedNodes].some(n => n.querySelector && n.querySelector('.ta-btn')))) { clearTimeout(t); t = setTimeout(pintar, 60); }
    }).observe(document.documentElement, { childList: true, subtree: true });

    window.TurnoAut = { abrir, pintar };
})();
