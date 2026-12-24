// Preloaded only by offline tests: fail closed on every non-fixture request.
const allowed = new URL(process.env.PLANB_FIXTURE_API).origin;
function verify(url) {
  if (new URL(url).origin !== allowed) throw new Error('non-fixture network denied');
}
for (const name of ['http', 'https']) {
  const module = require(name);
  const request = module.request;
  module.request = function (url, ...args) {
    if (typeof url === 'string' || url instanceof URL) verify(url);
    else verify(`${url.protocol || name + ':'}//${url.hostname || url.host}:${url.port || (name === 'http' ? 80 : 443)}`);
    return request.call(this, url, ...args);
  };
}
const fetch = globalThis.fetch;
globalThis.fetch = function (url, ...args) {
  verify(typeof url === 'string' || url instanceof URL ? url : url.url);
  return fetch.call(this, url, ...args);
};
