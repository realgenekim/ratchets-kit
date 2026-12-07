!function () {
  function twinB(things) {
    const out = [];
    for (const it of things) {
      if (it && it.name) { out.push(it.name.trim().toLowerCase()); }
      else if (it) { out.push(String(it.id)); }
    }
    return out.sort().filter((v, i, a) => a.indexOf(v) === i);
  }
  window.twinB = twinB;
}();
