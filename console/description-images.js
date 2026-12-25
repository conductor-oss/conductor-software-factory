// Clipboard images belong to one description and are submitted with that form.
window.DescriptionImages = (() => {
  const drafts = new WeakMap();
  const limit = 384 * 1024;
  async function encode(file, available) {
    if (!['image/png','image/jpeg','image/webp','image/gif'].includes(file.type))
      throw Error('Paste a PNG, JPEG, WebP or GIF image.');
    if (file.size > 20 * 1024 * 1024) throw Error('Paste an image smaller than 20 MB.');
    const image = await createImageBitmap(file);
    try {
      const canvas = document.createElement('canvas');
      let scale = Math.min(1, 2048 / Math.max(image.width, image.height));
      while (true) {
        canvas.width = Math.max(1, Math.round(image.width * scale));
        canvas.height = Math.max(1, Math.round(image.height * scale));
        const ctx = canvas.getContext('2d');
        ctx.fillStyle = '#fff';
        ctx.fillRect(0, 0, canvas.width, canvas.height);
        ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
        const url = canvas.toDataURL('image/jpeg', .86);
        if (bytes(url) <= available) return url;
        if (Math.max(canvas.width, canvas.height) <= 640)
          throw Error('These images are too large together. Remove an image or crop the screenshot.');
        scale *= .8;
      }
    } finally { image.close(); }
  }
  const bytes = url => Math.ceil((url.length - 'data:image/jpeg;base64,'.length) * .75);
  function mount(field, initial = [], changed = () => {}) {
    if (!field || drafts.has(field)) return;
    const urls = [...initial], strip = document.createElement('div'), hint = document.createElement('small');
    hint.setAttribute('role', 'status');
    field.after(strip, hint);
    let pending = Promise.resolve();
    const dismiss = document.createElement('button');
    dismiss.type = 'button'; dismiss.textContent = 'Discard failed paste'; dismiss.className = 'btn sm';
    function showDraftStatus() {
      dismiss.remove();
      hint.textContent = urls.length ? urls.length + (urls.length === 1 ? ' image attached.' : ' images attached.')
                                     : 'Paste screenshots here (up to 4).';
    }
    dismiss.onclick = () => { showDraftStatus(); field.focus(); };
    showDraftStatus();
    const required = field.required;
    function render() {
      field.required = required && !urls.length;
      strip.replaceChildren();
      urls.forEach((url, i) => {
        const img = document.createElement('img'), remove = document.createElement('button');
        img.src = url; img.alt = 'Pasted image ' + (i + 1); img.width = 88; img.height = 62;
        img.style.objectFit = 'contain';
        remove.type = 'button'; remove.className = 'btn sm'; remove.textContent = 'Remove';
        remove.setAttribute('aria-label', 'Remove image ' + (i + 1));
        remove.onclick = () => { urls.splice(i, 1); render(); changed([...urls]); if (!dismiss.isConnected) showDraftStatus(); };
        const figure = document.createElement('span'); figure.className = 'pasted-image'; figure.append(img, remove); strip.append(figure);
      });
    }
    render();
    field.addEventListener('paste', event => {
      const files = Array.from(event.clipboardData?.items || []).filter(i => i.kind === 'file' && i.type.startsWith('image/')).map(i => i.getAsFile()).filter(Boolean);
      if (!files.length) return;
      event.preventDefault();
      pending = pending.then(async () => {
        if (urls.length + files.length > 4) throw Error('Attach up to four images per description.');
        hint.textContent = 'Preparing image…';
        const additions = [];
        for (const file of files) additions.push(await encode(file, limit - [...urls,...additions].reduce((sum,url) => sum + bytes(url), 0)));
        urls.push(...additions); render(); changed([...urls]);
        showDraftStatus();
      }).catch(err => { hint.textContent = err.message || 'Could not read this image.'; hint.after(dismiss); });
    });
    drafts.set(field, async () => {
      await pending;
      // Keep the error and its recovery action together, including after a submit attempt.
      if (dismiss.isConnected) { dismiss.focus(); return null; }
      return [...urls];
    });
  }
  async function read(field) { return field && !field.disabled && drafts.has(field) ? drafts.get(field)() : []; }
  return {mount, read};
})();
