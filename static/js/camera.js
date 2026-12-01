
const video = document.getElementById("cameraVideo");
const startButton = document.getElementById("startCamera");
const photoButton = document.getElementById("takePhoto");
const retakeButton = document.getElementById("retakePhoto");

const canvas = document.getElementById("photoCanvas");
const capturedImage = document.getElementById("capturedImage");
const photoPreview = document.getElementById("photoPreview");
const cameraMessage = document.getElementById("cameraMessage");
const form = document.getElementById("photoForm");
const upload = document.getElementById("uploadPhoto");
const recognizeButton = document.getElementById("recognizePhoto");
const statusMessage = document.getElementById("photoStatus");
const manualField = document.getElementById("manualField");
const manualInput = document.getElementById("manualTemperature");
const toggleDisplay = document.getElementById("toggleDisplay");

let cameraStream = null;
let photo = null;
let previewUrl = null;
let needsPreview = false;
let cameraRegion = null;
let originalPreview = null;
let displayPreview = null;

function showDisplayZoom(zoomed) {
    if (toggleDisplay) {
        toggleDisplay.setAttribute("aria-pressed", String(zoomed));
        toggleDisplay.textContent = zoomed ? "Показать весь снимок" : "Увеличить дисплей";
    }
    capturedImage.src = zoomed ? displayPreview : originalPreview;
    capturedImage.hidden = false;
}

function showPhoto(file, region = null) {
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    photo = file;
    cameraRegion = region;
    needsPreview = /hei[cf]/i.test(file.type) || /\.hei[cf]$/i.test(file.name || "");
    capturedImage.hidden = false;
    previewUrl = URL.createObjectURL(photo);
    originalPreview = previewUrl;
    displayPreview = null;
    if (toggleDisplay) toggleDisplay.hidden = true;
    showDisplayZoom(false);
    statusMessage.textContent = "";
    manualInput.value = "";
    manualField.hidden = true;
    recognizeButton.textContent = "Распознать";
    photoPreview.hidden = false;
    recognizeButton.focus();
}

// Включение камеры
async function startCamera() {
    photoButton.disabled = true;

    try {
        if (!navigator.mediaDevices?.getUserMedia) {
            throw new Error("Камера недоступна в этом браузере");
        }

        // Останавливаем предыдущий поток
        if (cameraStream) {
            cameraStream.getTracks().forEach(track => track.stop());
            cameraStream = null;
        }

        cameraMessage.textContent = "Подключение камеры...";
        cameraMessage.hidden = false;

        cameraStream = await navigator.mediaDevices.getUserMedia({
            video: {
                facingMode: { ideal: "environment" }
            },
            audio: false
        });

        video.srcObject = cameraStream;
        await video.play();

        photoButton.disabled = false;

        cameraMessage.textContent =
            "Поместите показание температуры в красную рамку";

        // Кнопка ручного запуска больше не нужна
        startButton.hidden = true;

    } catch (error) {
        console.error("Ошибка камеры:", error);

        cameraMessage.textContent =
            "Не удалось включить камеру. Проверьте разрешения браузера.";

        cameraMessage.hidden = false;
        startButton.hidden = false;
        photoButton.disabled = true;
    }
}

// Создание снимка
function takePhoto() {
    if (!cameraStream || !video.videoWidth) {
        return;
    }

    canvas.width = video.videoWidth;
    canvas.height = video.videoHeight;

    const context = canvas.getContext("2d");

    context.drawImage(
        video,
        0,
        0,
        canvas.width,
        canvas.height
    );

    const frameBox = document.querySelector(".camera-target").getBoundingClientRect();
    const videoBox = video.getBoundingClientRect();
    const scale = Math.max(videoBox.width / canvas.width, videoBox.height / canvas.height);
    const width = canvas.width * scale;
    const height = canvas.height * scale;
    const startX = videoBox.left + (videoBox.width - width) / 2;
    const startY = videoBox.top + (videoBox.height - height) / 2;
    const clamp = number => Math.min(1, Math.max(0, number));
    const region = [
        clamp((frameBox.left - startX) / width), clamp((frameBox.top - startY) / height),
        clamp((frameBox.right - startX) / width), clamp((frameBox.bottom - startY) / height)
    ];
    canvas.toBlob(file => {
        if (file) showPhoto(file, region);
    }, "image/jpeg", 0.93);
}

// Повторная фотография
function retakePhoto() {
    photoPreview.hidden = true;
    capturedImage.removeAttribute("src");
    if (previewUrl) URL.revokeObjectURL(previewUrl);
    photo = null;
    previewUrl = null;
    upload.value = "";
    (photoButton.disabled ? upload : photoButton).focus();
}

async function submitPhoto() {
    if (!photo || recognizeButton.disabled) return;
    const data = new FormData(form);
    data.set("photo", photo, photo.name || "capture.jpg");
    if (cameraRegion) data.set("region", cameraRegion.join(","));
    if (needsPreview) data.set("needs_preview", "1");
    if (!manualField.hidden) {
        if (!manualInput.value.trim()) {
            manualInput.focus();
            return;
        }
        data.set("manual", manualInput.value);
    }

    recognizeButton.disabled = true;
    retakeButton.disabled = true;
    statusMessage.textContent = manualField.hidden ? "Распознаём температуру…" : "Сохраняем измерение…";
    try {
        const response = await fetch(form.action, {method: "POST", body: data});
        if (response.redirected) {
            location.assign(response.url);
            return;
        }
        const result = await response.json().catch(() => ({}));
        if (response.ok && result.url) {
            location.assign(result.url);
            return;
        }
        statusMessage.textContent = result.error ||
            (response.status === 413 ? "Размер снимка превышает 16 МБ." : "Не удалось выполнить проверку.");
        if (result.manual) {
            if (result.preview) {
                originalPreview = "data:image/jpeg;base64," + result.preview;
                showDisplayZoom(false);
            }
            if (result.display_preview && toggleDisplay) {
                displayPreview = "data:image/jpeg;base64," + result.display_preview;
                toggleDisplay.hidden = false;
            }
            manualField.hidden = false;
            recognizeButton.textContent = "Проверить и сохранить";
        }
    } catch {
        statusMessage.textContent = "Нет связи с сервером. Повторите отправку.";
    } finally {
        recognizeButton.disabled = false;
        retakeButton.disabled = false;
    }
}

// Выключение камеры
function stopCamera() {
    if (cameraStream) {
        cameraStream.getTracks().forEach(track => track.stop());
        cameraStream = null;
    }

    video.srcObject = null;
    photoButton.disabled = true;
}

// Обработчики кнопок
startButton.addEventListener("click", startCamera);
photoButton.addEventListener("click", takePhoto);
retakeButton.addEventListener("click", retakePhoto);
recognizeButton.addEventListener("click", submitPhoto);
toggleDisplay?.addEventListener("click", () => {
    showDisplayZoom(toggleDisplay.getAttribute("aria-pressed") !== "true");
});
function previewSelectedFile() {
    const file = upload.files[0];
    if (file && file !== photo) showPhoto(file);
}
upload.addEventListener("input", previewSelectedFile);
upload.addEventListener("change", previewSelectedFile);
capturedImage.addEventListener("error", () => {
    needsPreview = true;
    capturedImage.hidden = true;
});
form.addEventListener("submit", event => {
    event.preventDefault();
    submitPhoto();
});

// Автоматическое включение камеры
document.addEventListener("DOMContentLoaded", startCamera);
previewSelectedFile();

// Выключаем камеру при уходе со страницы
window.addEventListener("pagehide", stopCamera);
