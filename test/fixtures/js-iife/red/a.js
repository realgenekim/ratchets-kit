/* header comment (function(){ fake */
// (() => { also fake
(function () { 'use strict';
  function big(x) {
    if (x === 0) return 0; // c0
    if (x === 1) return 1; // c1
    if (x === 2) return 2; // c2
    if (x === 3) return 3; // c3
    if (x === 4) return 4; // c4
    if (x === 5) return 5; // c5
    if (x === 6) return 6; // c6
    if (x === 7) return 7; // c7
    if (x === 8) return 8; // c8
    if (x === 9) return 9; // c9
    if (x === 10) return 10; // c10
    if (x === 11) return 11; // c11
    if (x === 12) return 12; // c12
    if (x === 13) return 13; // c13
    if (x === 14) return 14; // c14
    if (x === 15) return 15; // c15
    return -1;
  }
  (() => {
    function nestedFn(y) { if (y) { return 1; } return 2; }
    window.N = nestedFn;
  })();
  window.B = big;
})(); window.after = 1;
