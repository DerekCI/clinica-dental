(function () {
  const doctoraEl = document.getElementById("doctora");
  const servicioEl = document.getElementById("servicio");
  const fechaEl = document.getElementById("fecha");
  const slotsWrap = document.getElementById("slots-wrap");
  const slotsEl = document.getElementById("slots");
  const horaEl = document.getElementById("hora");
  const submitBtn = document.getElementById("submit-btn");
  const errorEl = document.getElementById("form-error");
  const form = document.getElementById("booking-form");

  function showError(msg) {
    errorEl.textContent = msg;
    errorEl.classList.remove("hidden");
  }
  function clearError() {
    errorEl.classList.add("hidden");
    errorEl.textContent = "";
  }

  async function loadSlots() {
    horaEl.value = "";
    submitBtn.disabled = true;
    if (!doctoraEl.value || !servicioEl.value || !fechaEl.value) {
      slotsWrap.classList.add("hidden");
      return;
    }
    clearError();
    slotsWrap.classList.remove("hidden");
    slotsEl.innerHTML = "<span class=\"slots-empty\">Cargando horarios...</span>";

    const params = new URLSearchParams({
      doctora: doctoraEl.value,
      servicio: servicioEl.value,
      fecha: fechaEl.value,
    });
    const res = await fetch(`/api/disponibilidad?${params.toString()}`);
    const data = await res.json();

    if (!res.ok) {
      slotsEl.innerHTML = "";
      showError(data.error || "No se pudo cargar la disponibilidad.");
      return;
    }

    if (!data.slots.length) {
      slotsEl.innerHTML = "<span class=\"slots-empty\">No hay horarios disponibles ese día. Prueba otra fecha.</span>";
      return;
    }

    slotsEl.innerHTML = "";
    data.slots.forEach((slot) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "slot-btn";
      btn.textContent = slot;
      btn.addEventListener("click", () => {
        document.querySelectorAll(".slot-btn").forEach((b) => b.classList.remove("selected"));
        btn.classList.add("selected");
        horaEl.value = slot;
        submitBtn.disabled = false;
      });
      slotsEl.appendChild(btn);
    });
  }

  doctoraEl.addEventListener("change", loadSlots);
  servicioEl.addEventListener("change", loadSlots);
  fechaEl.addEventListener("change", loadSlots);

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!horaEl.value) {
      showError("Elige un horario disponible.");
      return;
    }
    clearError();
    submitBtn.disabled = true;
    submitBtn.textContent = "Enviando...";

    const formData = new FormData(form);
    const payload = Object.fromEntries(formData.entries());

    try {
      const res = await fetch("/api/citas", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await res.json();

      if (!res.ok) {
        showError(data.error || "No se pudo agendar la cita.");
        submitBtn.disabled = false;
        submitBtn.textContent = "Confirmar cita";
        if (res.status === 409) loadSlots();
        return;
      }

      const servicioTexto = servicioEl.options[servicioEl.selectedIndex].text;
      const doctoraTexto = doctoraEl.options[doctoraEl.selectedIndex].text;
      const params = new URLSearchParams({
        servicio: servicioTexto,
        doctora: doctoraTexto,
        fecha: fechaEl.value,
        hora: horaEl.value,
      });
      window.location.href = `/confirmacion?${params.toString()}`;
    } catch (err) {
      showError("Error de conexión. Intenta de nuevo.");
      submitBtn.disabled = false;
      submitBtn.textContent = "Confirmar cita";
    }
  });
})();
