(() => {
  "use strict";

  const toastStack = document.getElementById("toast-stack");
  const themeToggle = document.querySelector("[data-theme-toggle]");
  const root = document.documentElement;
  themeToggle.hidden = false;
  themeToggle.setAttribute("aria-pressed", String(root.dataset.theme === "dark"));
  themeToggle.addEventListener("click", () => {
    const dark = root.dataset.theme !== "dark";
    root.dataset.theme = dark ? "dark" : "light";
    themeToggle.setAttribute("aria-pressed", String(dark));
    document.querySelector('meta[name="theme-color"]').content = getComputedStyle(root).getPropertyValue("--bg").trim();
    try {
      localStorage.setItem("theme", root.dataset.theme);
    } catch {
      // Storage can be disabled; the theme still applies to the current page.
    }
  });

  document.querySelectorAll("[data-password-toggle]").forEach((button) => {
    const input = document.getElementById(button.getAttribute("aria-controls"));
    button.hidden = false;
    button.addEventListener("click", () => {
      const reveal = input.type === "password";
      input.type = reveal ? "text" : "password";
      button.setAttribute("aria-label", reveal ? "Приховати пароль" : "Показати пароль");
    });
  });

  document.querySelectorAll(".thumb img").forEach((image) => {
    image.addEventListener("error", () => image.remove(), { once: true });
    if (image.complete && !image.naturalWidth) image.remove();
  });

  document.querySelector(".alert[role=alert]")?.focus();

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
    const buttons = stepper.querySelectorAll("[data-step]");
    const updateLimits = () => {
      buttons.forEach((button) => {
        button.disabled = Number(button.dataset.step) < 0
          ? input.valueAsNumber <= Number(input.min)
          : input.valueAsNumber >= Number(input.max);
      });
    };
    updateLimits();
    input.addEventListener("input", updateLimits);
    buttons.forEach((button) => {
      button.addEventListener("click", () => {
        const nextValue = Number(input.value || 0) + Number(button.dataset.step);
        input.value = String(Math.min(Math.max(nextValue, Number(input.min)), Number(input.max)));
        updateLimits();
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
      const isChecked = button.getAttribute("aria-pressed") === "true";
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
        button.title = state.is_completed ? "Скасувати відмітку" : "Позначити переглянутим";
        button.setAttribute("aria-pressed", String(state.is_completed));
        row.classList.toggle("is-completed", state.is_completed);
        row.querySelector("[data-lesson-status]").textContent = state.is_completed ? "Переглянуто" : "";
        row.querySelector(".thumb__progress")?.remove();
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

  const focusedLesson = document.querySelector(".library .is-focused");
  if (focusedLesson && focusedLesson.getBoundingClientRect().bottom > window.innerHeight - 80) {
    focusedLesson.scrollIntoView({ block: "center" });
  }
})();
