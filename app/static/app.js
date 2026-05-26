/* ════════════════════════════════════════════════════════════
   Customer Intelligence — frontend interactions
   Alpine state + small vanilla helpers for HTMX-driven UI
   ════════════════════════════════════════════════════════════ */

// ---------- Alpine state factory ----------
function appState() {
  return {
    // Sidebar
    sidebarOpen: window.innerWidth >= 900,
    isDesktop: window.innerWidth >= 900,

    // Tab nav
    tab: 'manual',

    // Modal
    pushModalOpen: false,

    // Selection
    selectedCount: 0,

    init() {
      // Track viewport so sidebar logic stays sane
      window.addEventListener('resize', () => {
        this.isDesktop = window.innerWidth >= 900;
        if (this.isDesktop) this.sidebarOpen = true;
      });

      // Recompute selection whenever HTMX swaps content in
      document.body.addEventListener('htmx:afterSwap', () => {
        this.recountSelection();
      });

      // Reset push modal state after a push completes
      document.body.addEventListener('htmx:afterRequest', (evt) => {
        if (evt.detail.elt && evt.detail.elt.id === 'push-form'
            && evt.detail.successful) {
          setTimeout(() => { this.pushModalOpen = false; this.clearSelection(); }, 2200);
        }
      });

      // After any HTMX swap, if the saved-list is empty, show the empty state
      document.body.addEventListener('htmx:afterSwap', () => {
        const list = document.getElementById('saved-list');
        const empty = document.getElementById('saved-empty');
        if (list && empty) {
          empty.style.display = list.children.length === 0 ? '' : 'none';
        }
      });
    },

    recountSelection() {
      const checks = document.querySelectorAll('.row-check:checked');
      this.selectedCount = checks.length;
    },

    clearSelection() {
      document.querySelectorAll('.row-check, #select-all').forEach(cb => cb.checked = false);
      this.selectedCount = 0;
    },

    openPushModal() {
      // Inject selected customer ids into the push form as hidden inputs
      const container = document.getElementById('selected-ids-container');
      if (!container) {
        // AC not configured — modal will just show the alert
        this.pushModalOpen = true;
        return;
      }
      container.innerHTML = '';
      document.querySelectorAll('.row-check:checked').forEach(cb => {
        const input = document.createElement('input');
        input.type = 'hidden';
        input.name = 'customer_ids';
        input.value = cb.value;
        container.appendChild(input);
      });
      this.pushModalOpen = true;
    },

    exportCsv() {
      const results = document.querySelector('.results');
      if (!results) return;
      const signature = results.dataset.querySignature || '{}';

      // Build a hidden form and submit it (triggers download)
      const form = document.createElement('form');
      form.method = 'POST';
      form.action = '/segments/export';
      form.style.display = 'none';

      const sigInput = document.createElement('input');
      sigInput.name = 'query_signature';
      sigInput.value = signature;
      form.appendChild(sigInput);

      document.body.appendChild(form);
      form.submit();
      document.body.removeChild(form);
    },
  };
}

// ---------- Vanilla helpers (called from inline onchange / onclick) ----------
window.cisToggleAll = function(masterCheckbox) {
  const checks = document.querySelectorAll('.row-check');
  checks.forEach(cb => { cb.checked = masterCheckbox.checked; });
  // Notify Alpine to recount
  const appEl = document.querySelector('[x-data]');
  if (appEl && appEl._x_dataStack) {
    appEl._x_dataStack[0].recountSelection();
  }
};

window.cisRowToggle = function() {
  const appEl = document.querySelector('[x-data]');
  if (appEl && appEl._x_dataStack) {
    appEl._x_dataStack[0].recountSelection();
  }
  // Sync the master checkbox indeterminate state
  const all = document.querySelectorAll('.row-check');
  const checked = document.querySelectorAll('.row-check:checked');
  const master = document.getElementById('select-all');
  if (master) {
    master.checked = all.length > 0 && checked.length === all.length;
    master.indeterminate = checked.length > 0 && checked.length < all.length;
  }
};

window.cisSaveSegmentDialog = function() {
  const results = document.querySelector('.results');
  if (!results) return;
  const signature = results.dataset.querySignature || '{}';

  const name = window.prompt('Name this segment:');
  if (!name || !name.trim()) return;

  const description = window.prompt('Add a short description (optional):') || '';

  const fd = new FormData();
  fd.append('name', name.trim());
  fd.append('description', description.trim());
  fd.append('query_signature', signature);

  fetch('/segments/save', { method: 'POST', body: fd })
    .then(r => {
      if (!r.ok) throw new Error('Save failed');
      return r.text();
    })
    .then(html => {
      // Prepend to saved list if visible
      const list = document.getElementById('saved-list');
      if (list) {
        const wrap = document.createElement('div');
        wrap.innerHTML = html;
        list.prepend(wrap.firstElementChild);
      }
      // Hide the empty state since we now have at least one item
      const emptyMsg = document.getElementById('saved-empty');
      if (emptyMsg) emptyMsg.style.display = 'none';
      // Quick visual confirmation
      cisFlash('Segment saved');
    })
    .catch(err => cisFlash('Error: ' + err.message, true));
};

// Small toast helper
function cisFlash(message, isError = false) {
  const toast = document.createElement('div');
  toast.textContent = message;
  toast.style.cssText = `
    position: fixed; bottom: 80px; left: 50%; transform: translateX(-50%);
    padding: 10px 18px; border-radius: 100px;
    background: ${isError ? 'rgba(244, 113, 116, 0.95)' : 'rgba(126, 236, 208, 0.95)'};
    color: #0a0a0f; font-family: 'IBM Plex Sans', sans-serif;
    font-size: 13px; font-weight: 500;
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.4);
    z-index: 300; opacity: 0; transition: opacity 0.2s ease;
  `;
  document.body.appendChild(toast);
  requestAnimationFrame(() => { toast.style.opacity = '1'; });
  setTimeout(() => {
    toast.style.opacity = '0';
    setTimeout(() => toast.remove(), 250);
  }, 2400);
}
