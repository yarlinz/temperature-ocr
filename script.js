"use strict";

const rubles = new Intl.NumberFormat("ru-RU", {
  style: "currency", currency: "RUB", maximumFractionDigits: 0,
});
const percent = new Intl.NumberFormat("ru-RU", {style: "percent", maximumFractionDigits: 1});
const decimal = new Intl.NumberFormat("ru-RU", {maximumFractionDigits: 1});

function show(element, selector, value) {
  element.querySelector(selector).textContent = value;
}

function setBar(element, selector, value, max) {
  element.querySelector(selector).style.width = max > 0 ? (value / max * 100) + "%" : "0%";
}

function economics(element, {places, device, hosting, setup}) {
  const purchase = places * device;
  const deployment = setup + 12 * hosting;
  const difference = purchase - deployment;
  const max = Math.max(purchase, deployment);
  show(element, "[data-device-cost]", rubles.format(purchase));
  show(element, "[data-ocr-cost]", rubles.format(deployment));
  show(element, "[data-difference-label]", difference >= 0 ? "Экономия" : "Дополнительные затраты");
  show(element, "[data-difference]", rubles.format(Math.abs(difference)));
  show(element, "[data-percent]", purchase > 0 ? percent.format((deployment - purchase) / purchase) : "—");
  setBar(element, "[data-device-bar]", purchase, max);
  setBar(element, "[data-ocr-bar]", deployment, max);
  return true;
}

function accuracy(element, {shots, review, wrong}) {
  const accepted = shots - review;
  const correct = accepted - wrong;
  if (correct < 0) return false;
  show(element, "[data-share]", percent.format(correct / shots));
  show(element, "[data-correct]", correct);
  show(element, "[data-reviewed]", review);
  show(element, "[data-wrong]", wrong);
  show(element, "[data-accepted-share]", accepted > 0 ? percent.format(correct / accepted) : "нет автоматических ответов");
  const ring = element.querySelector("[data-ring]");
  ring.style.setProperty("--correct", (correct / shots * 100) + "%");
  ring.style.setProperty("--reviewed", ((correct + review) / shots * 100) + "%");
  return true;
}

function queue(jobs, staff, interval, service) {
  const freeAt = new Array(staff).fill(0);
  let totalWait = 0;
  let maxWait = 0;
  for (let job = 0; job < jobs; job += 1) {
    let firstFree = 0;
    for (let employee = 1; employee < freeAt.length; employee += 1) {
      if (freeAt[employee] < freeAt[firstFree]) firstFree = employee;
    }
    const arrival = job * interval;
    const start = Math.max(arrival, freeAt[firstFree]);
    const wait = start - arrival;
    totalWait += wait;
    maxWait = Math.max(maxWait, wait);
    freeAt[firstFree] = start + service;
  }
  const duration = Math.max(...freeAt);
  return {average: totalWait / jobs, maxWait, busy: jobs * service / (duration * staff)};
}

function simulation(element, values) {
  const results = [...element.querySelectorAll("[data-scenario]")].map(row => ({
    row,
    ...queue(values.jobs, values.staff, values.interval, values[row.dataset.scenario]),
  }));
  const max = Math.max(...results.map(result => result.average));
  for (const {row, average, maxWait, busy} of results) {
    show(row, "[data-wait]", decimal.format(average) + " с");
    show(row, "[data-details]", "Максимум " + decimal.format(maxWait) + " с · загрузка " + percent.format(busy));
    setBar(row, "[data-wait-bar]", average, max);
  }
  return true;
}

const calculators = {economics, accuracy, simulation};
for (const element of document.querySelectorAll("[data-calculator]")) {
  const form = element.querySelector("form");
  const inputs = [...form.querySelectorAll("input")];
  const update = () => {
    const values = Object.fromEntries(inputs.map(input => [input.name, input.valueAsNumber]));
    const valid = inputs.every(input => input.validity.valid) &&
      calculators[element.dataset.calculator](element, values);
    element.querySelector("[data-error]").hidden = valid;
    element.querySelector("[data-results]").hidden = !valid;
  };
  form.addEventListener("input", update);
  form.addEventListener("submit", event => event.preventDefault());
  update();
}
