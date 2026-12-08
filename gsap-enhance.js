/* Clean one-shot stats counter (zero looping animations or hidden scroll traps) */
(function () {
  var counters = document.querySelectorAll(".stat .num span[data-count]");
  if (!counters.length) return;

  function revealCounters() {
    counters.forEach(function (el) {
      var target = parseInt(el.getAttribute("data-count"), 10);
      if (!isNaN(target)) el.textContent = String(target);
    });
  }

  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches || !window.gsap || !window.ScrollTrigger) {
    revealCounters();
    return;
  }

  var gsap = window.gsap, ST = window.ScrollTrigger;
  gsap.registerPlugin(ST);

  counters.forEach(function (el) {
    var target = parseInt(el.getAttribute("data-count"), 10) || 0;
    el.textContent = String(target);
    var obj = { val: 0 };
    ScrollTrigger.create({
      trigger: el,
      start: "top 95%",
      once: true,
      onEnter: function () {
        gsap.to(obj, {
          val: target,
          duration: 0.9,
          ease: "power2.out",
          onUpdate: function () {
            el.textContent = String(Math.round(obj.val));
          }
        });
      }
    });
  });
})();
