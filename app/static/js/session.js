(() => {
  const token = document.querySelector('meta[name="csrf-token"]').content;
  const local = url => new URL(url || location.href, location.href).origin === location.origin;
  const original = window.fetch;
  window.fetch = function (resource, options = {}) {
    const req = resource instanceof Request ? resource : null;
    const method = (options.method || req?.method || 'GET').toUpperCase();
    if (local(req ? req.url : resource) && !['GET','HEAD','OPTIONS'].includes(method)) {
      const headers = new Headers(options.headers || req?.headers);
      headers.set('X-CSRFToken', token);
      options = {...options, headers};
    }
    return original.call(window, resource, options);
  };
  document.addEventListener('formdata', event => {
    const form = event.target;
    if (form.method.toLowerCase() === 'post' && local(form.action)) {
      event.formData.set('csrf_token', token);
    }
  });
})();
