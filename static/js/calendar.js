
const monthTitle = document.getElementById("calendarMonth");
const yearTitle = document.getElementById("calendarYear");
const calendarGrid = document.getElementById("calendarGrid");
const monthSummary = document.getElementById("monthSummary");
const summaryContent = document.getElementById("summaryContent");
const summaryLoadStatus = document.getElementById("summaryLoadStatus");

const recordsTitle = document.getElementById("recordsTitle");
const recordsCount = document.getElementById("recordsCount");
const recordsList = document.getElementById("recordsList");

const receivingFilter = document.getElementById("filterReceiving");
const shippingFilter = document.getElementById("filterShipping");

const monthNames = [
    "Январь", "Февраль", "Март", "Апрель",
    "Май", "Июнь", "Июль", "Август",
    "Сентябрь", "Октябрь", "Ноябрь", "Декабрь"
];

const page = document.querySelector(".calendar-page");
const statusMessage = document.getElementById("calendarStatus");
const [year, month, day] = page.dataset.today.split("-").map(Number);
const today = new Date(year, month - 1, day);
let displayedYear = today.getFullYear();
let displayedMonth = today.getMonth();
let selectedDate = new Date(
    today.getFullYear(),
    today.getMonth(),
    today.getDate()
);

let monthRecords = [];
let pendingRequest = null;

function dateKey(year, month, day) {
    return [
        year,
        String(month + 1).padStart(2, "0"),
        String(day).padStart(2, "0")
    ].join("-");
}

function isVisible(record) {
    return (
        (record.type === "receiving" && receivingFilter.checked) ||
        (record.type === "shipping" && shippingFilter.checked)
    );
}

function renderSummary() {
    if (!monthSummary) return;
    const operations = {receiving: receivingFilter.checked, shipping: shippingFilter.checked};
    const selected = Object.keys(operations).filter(type => operations[type]);
    const totals = {total: [0, 0, 0], receiving: [0, 0, 0], shipping: [0, 0, 0]};

    for (const record of monthRecords) {
        if (!isVisible(record)) continue;
        const status = record.ok ? 1 : 2;
        totals[record.type][0]++;
        totals[record.type][status]++;
        totals.total[0]++;
        totals.total[status]++;
    }

    for (const row of monthSummary.querySelectorAll("[data-summary-row]")) {
        const type = row.dataset.summaryRow;
        row.hidden = type !== "total" && !operations[type];
        row.querySelectorAll("td").forEach((cell, index) => {
            cell.textContent = totals[type][index];
        });
    }

    const noOperations = selected.length === 0;
    monthSummary.querySelector("#summaryTable").hidden = noOperations;
    monthSummary.querySelector("#summaryNoFilters").hidden = !noOperations;
    const [total, inRange, outOfRange] = totals.total;
    monthSummary.querySelector("#summaryAnnouncement").textContent = noOperations
        ? ""
        : `Всего ${total}. В норме ${inRange}. С отклонением ${outOfRange}.`;
}

function renderCalendar() {
    monthTitle.textContent = monthNames[displayedMonth];
    yearTitle.textContent = displayedYear;

    calendarGrid.replaceChildren();

    const firstDay = new Date(displayedYear, displayedMonth, 1);
    const numberOfDays = new Date(
        displayedYear,
        displayedMonth + 1,
        0
    ).getDate();

    const startOffset = (firstDay.getDay() + 6) % 7;
    const numberOfCells = Math.ceil(
        (startOffset + numberOfDays) / 7
    ) * 7;

    for (let cell = 0; cell < numberOfCells; cell++) {
        const day = cell - startOffset + 1;

        if (day < 1 || day > numberOfDays) {
            const empty = document.createElement("div");
            empty.className = "calendar-day";
            calendarGrid.appendChild(empty);
            continue;
        }

        const button = document.createElement("button");
        button.type = "button";
        button.className = "calendar-day";

        const isSelected =
            selectedDate.getFullYear() === displayedYear &&
            selectedDate.getMonth() === displayedMonth &&
            selectedDate.getDate() === day;

        const isToday =
            today.getFullYear() === displayedYear &&
            today.getMonth() === displayedMonth &&
            today.getDate() === day;

        if (isSelected) button.classList.add("selected");
        if (isToday) button.classList.add("today");

        button.setAttribute(
            "aria-label",
            `${day} ${monthNames[displayedMonth]} ${displayedYear}`
        );

        const number = document.createElement("span");
        number.className = "calendar-day-number";
        number.textContent = day;

        const markers = document.createElement("span");
        markers.className = "calendar-day-markers";

        const key = dateKey(displayedYear, displayedMonth, day);
        const dayRecords = monthRecords.filter(
            record => record.date === key && isVisible(record)
        );

        for (const type of ["receiving", "shipping"]) {
            if (dayRecords.some(record => record.type === type)) {
                const marker = document.createElement("span");
                marker.className = `calendar-marker ${type}`;
                markers.appendChild(marker);
            }
        }

        button.append(number, markers);

        button.addEventListener("click", () => {
            selectedDate = new Date(
                displayedYear,
                displayedMonth,
                day
            );

            renderCalendar();
            renderRecords();
        });

        calendarGrid.appendChild(button);
    }
}

function renderRecords() {
    const key = dateKey(
        selectedDate.getFullYear(),
        selectedDate.getMonth(),
        selectedDate.getDate()
    );

    const records = monthRecords.filter(
        record => record.date === key && isVisible(record)
    );

    recordsTitle.textContent =
        `${selectedDate.getDate()} ${monthNames[selectedDate.getMonth()].toLowerCase()}`;

    recordsCount.textContent = `${records.length} измерений`;
    recordsList.replaceChildren();

    if (records.length === 0) {
        const empty = document.createElement("p");
        empty.className = "calendar-empty";
        empty.textContent = "За выбранную дату измерений нет.";
        recordsList.appendChild(empty);
        return;
    }

    for (const record of records) {
        const row = document.createElement("a");
        row.href = record.url;
        row.className = "calendar-record";

        const line = document.createElement("span");
        line.className = `calendar-record-line ${record.type}`;

        const info = document.createElement("div");
        info.className = "calendar-record-info";

        const name = document.createElement("div");
        name.className = "calendar-record-name";
        name.textContent = record.product;

        const meta = document.createElement("div");
        meta.className = "calendar-record-meta";
        meta.textContent =
            `${record.type === "receiving" ? "Приёмка" : "Отгрузка"} · ${record.time}`;

        const temperature = document.createElement("div");
        temperature.className =
            `calendar-record-temperature ${record.ok ? "ok" : "bad"}`;
        temperature.textContent = record.temperature;

        info.append(name, meta);
        row.append(line, info, temperature);
        const entry = document.createElement("div");
        entry.className = "calendar-record-entry";
        entry.append(row);
        if (record.photo_url) {
            const photo = document.createElement("a");
            photo.href = record.photo_url;
            photo.dataset.measurementPhoto = "";
            photo.className = "calendar-record-photo";
            photo.textContent = "Фото";
            photo.setAttribute("aria-label", `Открыть фотографию: ${record.product}, ${record.time}`);
            entry.append(photo);
        }
        recordsList.append(entry);
    }
}

function changeMonth(amount) {
    const next = new Date(
        displayedYear,
        displayedMonth + amount,
        1
    );

    displayedYear = next.getFullYear();
    displayedMonth = next.getMonth();

    selectedDate = new Date(displayedYear, displayedMonth, 1);
    loadMonth();
}

document.getElementById("previousMonth")
    .addEventListener("click", () => changeMonth(-1));

document.getElementById("nextMonth")
    .addEventListener("click", () => changeMonth(1));

function updateVisibleRecords() {
    renderCalendar();
    renderRecords();
    renderSummary();
}

receivingFilter.addEventListener("change", updateVisibleRecords);
shippingFilter.addEventListener("change", updateVisibleRecords);

async function loadMonth() {
    pendingRequest?.abort();
    pendingRequest = new AbortController();
    const {signal} = pendingRequest;
    monthRecords = [];
    if (summaryContent) summaryContent.hidden = true;
    if (summaryLoadStatus) {
        summaryLoadStatus.hidden = false;
        summaryLoadStatus.textContent = "Загружаем сводку…";
    }
    renderCalendar();
    recordsCount.textContent = "";
    recordsList.replaceChildren();
    statusMessage.textContent = "Загружаем измерения…";
    try {
        const monthKey = dateKey(displayedYear, displayedMonth, 1).slice(0, 7);
        const response = await fetch(`${page.dataset.recordsUrl}?month=${monthKey}`, {signal});
        if (response.redirected) {
            location.assign(response.url);
            return;
        }
        if (!response.ok) throw new Error("Calendar request failed");
        const records = await response.json();
        if (signal.aborted) return;
        monthRecords = records;
        statusMessage.textContent = "";
        updateVisibleRecords();
        if (summaryContent) summaryContent.hidden = false;
        if (summaryLoadStatus) summaryLoadStatus.hidden = true;
    } catch {
        if (signal.aborted) return;
        statusMessage.textContent = "Не удалось загрузить измерения за этот месяц.";
        if (summaryLoadStatus) summaryLoadStatus.textContent = "Не удалось загрузить сводку за этот месяц.";
    }
}

loadMonth();
