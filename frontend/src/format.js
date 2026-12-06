/** A friendly first name from an email address: "prince23ch@gmail.com" -> "Prince", "john.smith@x.com" -> "John". */
export function firstName(email) {
  const local = String(email ?? "").split("@")[0];
  const first = local.split(/[._+-]/)[0] || local;
  const letters = first.match(/^[A-Za-z]+/)?.[0] ?? first;
  return letters ? letters.charAt(0).toUpperCase() + letters.slice(1).toLowerCase() : "there";
}

/** US dollars with two decimal places, e.g. 1.5 -> "$1.50". */
export function money(amount) {
  return `$${Number(amount ?? 0).toFixed(2)}`;
}
