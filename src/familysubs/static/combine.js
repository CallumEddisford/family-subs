/** Pair two files for one download, independently of the media library. */
export function setupCombine(dialog, api, preview) {
  const form = dialog.querySelector("form");
  const inputs = [...form.querySelectorAll('input[type="file"]')];
  const swap = form.querySelector("[data-swap-files]");
  const submit = form.querySelector('[type="submit"]');
  const error = form.querySelector('[role="alert"]');
  const timing = form.querySelector("#timing");
  const line = form.querySelector("#shift-line");
  const seconds = form.querySelector("#shift-seconds");
  const controls = [...inputs, line, seconds];
  let revision = 0;

  function update(event) {
    if (event && inputs.includes(event.target)) seconds.value = "";
    timing.querySelector("summary").textContent = seconds.value
      ? `${line.selectedOptions[0].text} · ${seconds.value} s`
      : "Adjust timing";
    const files = inputs.map((input) => input.files[0]);
    const invalid = files.find(
      (file) =>
        file &&
        (!file.size ||
          file.size > 8 * 1024 * 1024 ||
          !/\.(srt|vtt)$/i.test(file.name)),
    );
    error.textContent = invalid
      ? "Choose a non-empty SRT or WebVTT file up to 8 MB."
      : "";
    inputs.forEach((input, index) => {
      const slot = input.closest("label");
      slot.classList.toggle("has-file", Boolean(files[index]));
      slot.querySelector("[data-name]").textContent =
        files[index]?.name || "Choose a file";
    });
    submit.disabled = Boolean(invalid) || !files.every(Boolean);
    swap.disabled = !files.some(Boolean);
  }

  form.addEventListener("change", update);
  seconds.addEventListener("input", update);
  seconds.addEventListener("invalid", () => {
    timing.open = true;
  });
  swap.addEventListener("click", () => {
    const first = inputs[0].files;
    inputs[0].files = inputs[1].files;
    inputs[1].files = first;
    if (seconds.value) {
      const [which, direction] = line.value.split("-");
      line.value = (which === "top" ? "bottom" : "top") + "-" + direction;
    }
    update();
  });
  dialog
    .querySelector("[data-close]")
    .addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => {
    revision++;
    form.reset();
    timing.open = false;
    controls.forEach((input) => (input.disabled = false));
    submit.textContent = "Preview subtitles";
    update();
  });
  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    if (submit.disabled) return;
    const request = ++revision;
    const [top, bottom] = inputs.map((input) => input.files[0]);
    error.textContent = "";
    submit.disabled = swap.disabled = true;
    controls.forEach((input) => (input.disabled = true));
    submit.textContent = "Combining…";
    try {
      const params = new URLSearchParams({ top_size: top.size });
      if (seconds.value !== "") {
        const [which, direction] = line.value.split("-");
        const milliseconds = Math.round(seconds.valueAsNumber * 1000);
        params.set(
          "shift_ms",
          String(direction === "earlier" ? -milliseconds : milliseconds),
        );
        params.set("move_bottom", String(which === "bottom"));
      }
      const result = await api(
        "/combine?" + params,
        "POST",
        new Blob([top, bottom], { type: "application/octet-stream" }),
      );
      if (!dialog.open || revision !== request) return;
      const stem = top.name.replace(/\.(srt|vtt)$/i, "");
      const base =
        stem.replace(/\.[a-z]{2,3}(?:[-_][a-z]{2,4}){0,2}$/i, "") || stem;
      await preview({ ...result, filename: base + ".mul.srt" });
    } catch (problem) {
      if (dialog.open && revision === request)
        error.textContent = problem.message;
    } finally {
      if (revision === request) {
        controls.forEach((input) => (input.disabled = false));
        swap.disabled = submit.disabled = false;
        submit.textContent = "Preview subtitles";
      }
    }
  });
  update();
}
