var api = (function () {
  function twinA(items) {
    const out = [];
    for (const it of items) {
      if (it && it.name) { out.push(it.name.trim().toLowerCase()); }
      else if (it) { out.push(String(it.id)); }
    }
    return out.sort().filter((v, i, a) => a.indexOf(v) === i);
  }
  return { twinA };
})();
