(() => {
  const dialog = document.querySelector("#booking-dialog");
  const serviceSelect = document.querySelector("#service-select");
  const dateInput = document.querySelector("#booking-date");
  const timeSelect = document.querySelector("#booking-time");
  const feedback = document.querySelector("#booking-feedback");
  const menuToggle = document.querySelector(".menu-toggle");
  const nav = document.querySelector(".main-nav");

  document.querySelectorAll("[data-open-booking]").forEach((button) => {
    button.addEventListener("click", () => {
      if (!dialog) return;
      if (button.dataset.service && serviceSelect) {
        serviceSelect.value = button.dataset.service;
      }
      dialog.showModal();
      loadTimes();
    });
  });

  document.querySelectorAll("[data-close-booking]").forEach((button) => {
    button.addEventListener("click", () => dialog?.close());
  });

  if (dialog) {
    dialog.addEventListener("click", (event) => {
      if (event.target === dialog) dialog.close();
    });
  }

  async function loadTimes() {
    if (!dateInput || !timeSelect) return;
    timeSelect.disabled = true;
    timeSelect.innerHTML = '<option value="">Buscando horários...</option>';
    if (feedback) feedback.textContent = "";
    try {
      const response = await fetch(`/api/horarios?data=${encodeURIComponent(dateInput.value)}`);
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Não foi possível carregar os horários.");
      timeSelect.innerHTML = "";
      if (result.horarios.length === 0) {
        timeSelect.add(new Option("Sem horários disponíveis", ""));
        if (feedback) feedback.textContent = "Não há horários disponíveis nesta data.";
      } else {
        timeSelect.add(new Option("Escolha um horário", ""));
        result.horarios.forEach((time) => timeSelect.add(new Option(time, time)));
      }
    } catch (error) {
      timeSelect.innerHTML = '<option value="">Erro ao carregar</option>';
      if (feedback) feedback.textContent = error.message;
    } finally {
      timeSelect.disabled = timeSelect.options.length < 2;
    }
  }

  dateInput?.addEventListener("change", loadTimes);
  if (dateInput) loadTimes();

  menuToggle?.addEventListener("click", () => {
    const expanded = menuToggle.getAttribute("aria-expanded") === "true";
    menuToggle.setAttribute("aria-expanded", String(!expanded));
    nav?.classList.toggle("nav-open", !expanded);
  });
  nav?.querySelectorAll("a").forEach((link) => {
    link.addEventListener("click", () => {
      nav.classList.remove("nav-open");
      menuToggle?.setAttribute("aria-expanded", "false");
    });
  });

  document.querySelectorAll("form[data-confirm]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      if (!window.confirm(form.dataset.confirm)) event.preventDefault();
    });
  });

  const revealItems = document.querySelectorAll(".reveal");
  if ("IntersectionObserver" in window) {
    const observer = new IntersectionObserver((entries, currentObserver) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) {
          entry.target.classList.add("is-visible");
          currentObserver.unobserve(entry.target);
        }
      });
    }, { threshold: 0.12 });
    revealItems.forEach((item) => observer.observe(item));
  } else {
    revealItems.forEach((item) => item.classList.add("is-visible"));
  }
})();
