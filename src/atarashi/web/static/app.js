document.addEventListener("click", (event) => {
  if (event.target.id !== "add-keyword") return;
  const rows = document.getElementById("keywords");
  const row = rows.lastElementChild.cloneNode(true);
  row.querySelector("[name=kw_text]").value = "";
  row.querySelector("[name=kw_weight]").value = "3";
  rows.append(row);
  row.querySelector("[name=kw_text]").focus();
});

// Baris terakhir hanya dikosongkan: "+ Kata kunci" menyalin baris itu.
document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-remove-keyword]");
  if (!button) return;
  const row = button.closest(".kw");
  if (row.parentElement.children.length > 1) {
    row.remove();
  } else {
    row.querySelector("[name=kw_text]").value = "";
    row.querySelector("[name=kw_weight]").value = "3";
  }
});

document.addEventListener("submit", (event) => {
  const question = event.target.dataset.confirm;
  if (question && !confirm(question)) event.preventDefault();
});

document.addEventListener("click", (event) => {
  const option = event.target.closest("[data-pick]");
  if (option) {
    const box = option.closest(".origin");
    const chosen = box.querySelector(".chosen");
    const { value } = option.dataset;
    if (![...chosen.querySelectorAll("input")].some((input) => input.value === value)) {
      const item = document.createElement("li");
      const input = Object.assign(document.createElement("input"), { type: "hidden", name: option.dataset.pick, value });
      const name = document.createElement("span");
      name.textContent = value.slice(value.indexOf("|") + 1);
      const remove = Object.assign(document.createElement("button"), { type: "button", textContent: "×" });
      remove.dataset.remove = "";
      remove.setAttribute("aria-label", `Hapus ${name.textContent}`);
      item.append(input, name, remove);
      chosen.append(item);
    }
    box.querySelector(".found").replaceChildren();
    const search = box.querySelector("[type=search]");
    search.value = "";
    search.focus();
  } else if (event.target.closest("[data-remove]")) {
    event.target.closest("li").remove();
  }
});

// Enter di kotak pencarian nama tidak boleh menyimpan seluruh formulir.
document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && event.target.closest(".origin")?.contains(event.target) && event.target.type === "search") {
    event.preventDefault();
  }
});
