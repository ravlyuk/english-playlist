(() => {
  "use strict";

  const toastStack = document.getElementById("toast-stack");

  const toast = (message, kind = "info", timeoutMs = 3500) => {
    const element = document.createElement("div");
    element.className = `toast toast--${kind}`;
    element.textContent = message;
    toastStack.append(element);
    requestAnimationFrame(() => element.classList.add("is-visible"));
    setTimeout(() => {
      element.classList.remove("is-visible");
      element.addEventListener("transitionend", () => element.remove(), { once: true });
    }, timeoutMs);
  };

  window.App = { toast };

  document.querySelectorAll("[data-autohide]").forEach((element) => {
    setTimeout(() => element.classList.add("is-hidden"), 4000);
    if (location.search.includes("notice=")) {
      const url = new URL(location.href);
      url.searchParams.delete("notice");
      history.replaceState(null, "", url);
    }
  });

  const browserTimezone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  document.querySelectorAll("[data-browser-timezone]").forEach((input) => {
    if (browserTimezone) input.value = browserTimezone;
  });

  const timezoneSelect = document.querySelector("[data-timezone-select]");
  document.querySelector("[data-detect-timezone]")?.addEventListener("click", () => {
    const hasOption = [...timezoneSelect.options].some((option) => option.value === browserTimezone);
    if (hasOption) {
      timezoneSelect.value = browserTimezone;
      toast(`Часовий пояс: ${browserTimezone}`);
    } else {
      toast("Не вдалося визначити часовий пояс", "error");
    }
  });

  document.querySelectorAll("[data-speed-input]").forEach((input) => {
    const options = input.closest(".field")?.querySelectorAll("[data-rate]") ?? [];
    options.forEach((button) => {
      button.addEventListener("click", () => {
        input.value = button.dataset.rate;
        options.forEach((other) => {
          const isActive = other === button;
          other.classList.toggle("is-active", isActive);
          other.setAttribute("aria-pressed", String(isActive));
        });
      });
    });
  });

  document.querySelectorAll("[data-stepper]").forEach((stepper) => {
    const input = stepper.querySelector("input");
    stepper.querySelectorAll("[data-step]").forEach((button) => {
      button.addEventListener("click", () => {
        const nextValue = Number(input.value || 0) + Number(button.dataset.step);
        input.value = String(Math.min(Math.max(nextValue, Number(input.min)), Number(input.max)));
      });
    });
  });

  document.querySelectorAll("[data-confirm]").forEach((button) => {
    button.addEventListener("click", (event) => {
      if (!confirm(button.dataset.confirm)) event.preventDefault();
    });
  });

  document.querySelectorAll("[data-toggle-completion]").forEach((button) => {
    button.addEventListener("click", async () => {
      const row = button.closest("[data-lesson-row]");
      const isChecked = button.classList.contains("is-checked");
      if (isChecked && !confirm("Скасувати відмітку? Прогрес перегляду цього уроку буде скинуто.")) return;

      button.disabled = true;
      try {
        const response = await fetch(`/api/videos/${row.dataset.youtubeId}/completion`, {
          method: isChecked ? "DELETE" : "PUT",
          headers: { Accept: "application/json" },
        });
        if (response.status === 401) {
          location.href = "/login";
          return;
        }
        if (!response.ok) throw new Error(String(response.status));
        const state = await response.json();
        button.classList.toggle("is-checked", state.is_completed);
        button.setAttribute("aria-pressed", String(state.is_completed));
        row.classList.toggle("is-completed", state.is_completed);
        toast(
          state.is_completed
            ? `Зараховано · сьогодні ${state.today_completed}/${state.today_target}`
            : "Відмітку скасовано",
          state.is_completed ? "success" : "info",
        );
      } catch (error) {
        toast("Не вдалося зберегти", "error");
      } finally {
        button.disabled = false;
      }
    });
  });

  document.querySelector(".lesson-row.is-focused")?.scrollIntoView({ block: "center" });
})();
