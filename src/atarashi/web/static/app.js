document.addEventListener("click", (event) => {
  if (event.target.id !== "add-keyword") return;
  const rows = document.getElementById("keywords");
  const row = rows.lastElementChild.cloneNode(true);
  row.querySelector("[name=kw_text]").value = "";
  row.querySelector("[name=kw_weight]").value = "3";
  rows.append(row);
  row.querySelector("[name=kw_text]").focus();
});

document.addEventListener("submit", (event) => {
  const question = event.target.dataset.confirm;
  if (question && !confirm(question)) event.preventDefault();
});
