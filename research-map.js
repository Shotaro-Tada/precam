// Home: touching a field or a topic on the research map keeps only the lines that lead to it.
(function () {
  var map = document.querySelector('.research-map');
  if (!map) return;
  var edges = Array.prototype.slice.call(map.querySelectorAll('.map-edge'));
  var nodes = Array.prototype.slice.call(map.querySelectorAll('.map-node'));
  var sectors = {
    'sector-semiconductors': ['wide-bandgap-films', 'ceramic-powders', 'dielectrics'],
    'sector-healthcare': ['biomaterials'],
    'sector-energy-chemistry': ['small-molecule', 'photocatalysis', 'ammonia']
  };
  var CORE = 'precursor-chemistry';

  // On a phone the map is wider than the screen: start at the fields of application.
  map.scrollLeft = map.scrollWidth;

  function show(targets) {
    var on = {}, sources = {};
    targets.forEach(function (n) { on[n] = true; });
    var lit = edges.filter(function (e) {
      var hit = targets.indexOf(e.dataset.to) >= 0 || targets.indexOf(e.dataset.from) >= 0;
      if (hit) { sources[e.dataset.from] = true; on[e.dataset.from] = on[e.dataset.to] = true; }
      return hit;
    });
    edges.forEach(function (e) {
      if (e.dataset.from === CORE && sources[e.dataset.to]) { lit.push(e); on[CORE] = true; }
    });
    map.classList.add('is-active');
    edges.forEach(function (e) { e.classList.toggle('is-on', lit.indexOf(e) >= 0); });
    nodes.forEach(function (n) { n.classList.toggle('is-on', !!on[n.dataset.node]); });
  }
  function clear() { map.classList.remove('is-active'); }

  nodes.forEach(function (n) {
    var go = function () { show([n.dataset.node]); };
    n.addEventListener('mouseenter', go);
    n.addEventListener('mouseleave', clear);
    if (n.parentNode.tagName.toLowerCase() === 'a') {
      n.parentNode.addEventListener('focus', go);
      n.parentNode.addEventListener('blur', clear);
    }
  });
  Array.prototype.forEach.call(map.querySelectorAll('.map-sector'), function (s) {
    s.addEventListener('mouseenter', function () { show(sectors[s.dataset.sector]); });
    s.addEventListener('mouseleave', clear);
  });
})();
