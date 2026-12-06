(() => {
  document.querySelectorAll("[data-timeline-lab]").forEach((lab) => {
    const steps = Array.from(lab.querySelectorAll("[data-timeline-step]"));
    if (!steps.length) return;

    const previous = lab.querySelector("[data-timeline-prev]");
    const next = lab.querySelector("[data-timeline-next]");
    const reset = lab.querySelector("[data-timeline-reset]");
    const status = lab.querySelector("[data-timeline-status]");
    const fill = lab.querySelector("[data-timeline-fill]");
    let current = 0;

    const render = () => {
      steps.forEach((step, index) => {
        step.hidden = index !== current;
      });
      status.textContent = `第 ${current + 1} / ${steps.length} 步 · ${steps[current].dataset.title}`;
      fill.style.width = `${((current + 1) / steps.length) * 100}%`;
      previous.disabled = current === 0;
      next.disabled = current === steps.length - 1;
      next.textContent = current === steps.length - 1 ? "推演完成" : "下一步";
    };

    previous.addEventListener("click", () => {
      if (current > 0) {
        current -= 1;
        render();
      }
    });

    next.addEventListener("click", () => {
      if (current < steps.length - 1) {
        current += 1;
        render();
      }
    });

    reset.addEventListener("click", () => {
      current = 0;
      render();
    });

    lab.classList.add("is-enhanced");
    render();
  });
})();
