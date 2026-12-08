// Viewer request. www -> apex (301, before the cache, so a cached redirect can never be
// served on the apex), then map clean directory URLs onto Astro's /dir/index.html files,
// which a private S3 origin does not do by itself.
function handler(event) {
  var req = event.request;
  var qs = Object.keys(req.querystring).map(function (k) {
    var v = req.querystring[k];
    return v.value === '' ? k : k + '=' + v.value;
  }).join('&');
  qs = qs ? '?' + qs : '';
  if (req.headers.host && req.headers.host.value === 'www.storkseek.com') {
    return redirect('https://storkseek.com' + req.uri + qs);
  }
  if (req.uri.endsWith('/')) {
    req.uri += 'index.html';
  } else if (req.uri.split('/').pop().indexOf('.') === -1) {
    return redirect(req.uri + '/' + qs);
  }
  return req;
}

function redirect(location) {
  return {
    statusCode: 301,
    statusDescription: 'Moved Permanently',
    headers: { location: { value: location } },
  };
}
