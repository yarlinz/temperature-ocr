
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

const workspace = document.getElementById("scanWorkspace");
const productPicker = document.getElementById("productPicker");
const openProductPicker = document.getElementById("openProductPicker");
const selectedName = document.getElementById("scanSelectedName");
const scanNorm = document.getElementById("scanNorm");
const scanHint = document.getElementById("scanHint");
const previewProduct = document.getElementById("previewProduct");
const navigation = document.getElementById("scanNavigation");
const navigationButton = document.getElementById("openNavigation");

let cameraStream = null;
let cameraRequest = 0;
let cameraReady = false;
let selectedProduct = productPicker.querySelector('[aria-pressed="true"]');
let photo = null;
let previewUrl = null;
let needsPreview = false;
let cameraRegion = null;
let originalPreview = null;
let displayPreview = null;

function updateProduct() {
    const selected = Boolean(selectedProduct);
    if (selected) {
        form.action = selectedProduct.dataset.action;
        selectedName.textContent = selectedProduct.querySelector("span").textContent;
        scanNorm.textContent = "Норма: " + selectedProduct.dataset.norm;
    } else {
        form.removeAttribute("action");
    }
    scanNorm.hidden = !selected;
    scanHint.hidden = selected;
    photoButton.disabled = !selected || !cameraReady;
    upload.disabled = !selected;
}

function showDisplayZoom(zoomed) {
    if (toggleDisplay) {
        toggleDisplay.setAttribute("aria-pressed", String(zoomed));
        toggleDisplay.textContent = zoomed ? "Показать весь снимок" : "Увеличить дисплей";
    }
    capturedImage.src = zoomed ? displayPreview : originalPreview;
    capturedImage.hidden = false;
}

function showPhoto(file, region = null) {
    if (!selectedProduct) return;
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
    previewProduct.textContent = selectedName.textContent;
    photoPreview.hidden = false;
    workspace.inert = true;
    recognizeButton.focus();
}

// Включение камеры
async function startCamera() {
    stopCamera();
    const requestId = cameraRequest;
    startButton.hidden = true;
    cameraMessage.textContent = "Подключаем камеру…";

    try {
        if (!navigator.mediaDevices?.getUserMedia) {
            throw new Error("Камера недоступна");
        }
        const stream = await navigator.mediaDevices.getUserMedia({
            video: { facingMode: { ideal: "environment" } },
            audio: false
        });
        if (requestId !== cameraRequest) {
            stream.getTracks().forEach(track => track.stop());
            return;
        }
        cameraStream = stream;
        video.srcObject = stream;
        await video.play();
        if (requestId !== cameraRequest) return;
        cameraReady = true;
        workspace.classList.add("camera-live");
        cameraMessage.textContent = "Поместите дисплей термометра в рамку";
        updateProduct();
    } catch (error) {
        if (requestId !== cameraRequest) return;
        stopCamera();
        cameraMessage.textContent = error.name === "NotAllowedError"
            ? "Разрешите камеру в браузере или загрузите фото"
            : "Камера недоступна. Можно загрузить готовое фото";
        startButton.hidden = false;
    }
}

// Создание снимка
function takePhoto() {
    if (photoButton.disabled || !video.videoWidth) {
        return;
    }

    const capturedProduct = selectedProduct;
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
        if (file && capturedProduct === selectedProduct && !navigation.open && !productPicker.open) {
            showPhoto(file, region);
        }
    }, "image/jpeg", 0.93);
}

// Повторная фотография
function retakePhoto() {
    photoPreview.hidden = true;
    workspace.inert = false;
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
    cameraRequest += 1;
    if (cameraStream) {
        cameraStream.getTracks().forEach(track => track.stop());
        cameraStream = null;
    }

    video.srcObject = null;
    cameraReady = false;
    workspace.classList.remove("camera-live");
    updateProduct();
}

// Обработчики кнопок
startButton.addEventListener("click", startCamera);
function positionProductPicker() {
    const trigger = openProductPicker.getBoundingClientRect();
    const belowTrigger = Math.max(12, trigger.bottom + 6);
    const top = window.innerHeight - belowTrigger >= 236 ? belowTrigger : 12;
    productPicker.style.setProperty("--picker-top", top + "px");
    productPicker.style.setProperty("--picker-left", trigger.left + "px");
    productPicker.style.setProperty("--picker-width", trigger.width + "px");
}

openProductPicker.addEventListener("click", () => {
    positionProductPicker();
    productPicker.showModal();
    openProductPicker.setAttribute("aria-expanded", "true");
    selectedProduct?.focus();
});
productPicker.addEventListener("close", () => {
    openProductPicker.setAttribute("aria-expanded", "false");
});
window.addEventListener("resize", () => {
    if (productPicker.open) positionProductPicker();
});
productPicker.addEventListener("click", event => {
    const choice = event.target.closest(".scan-product-choice");
    if (choice) {
        selectedProduct?.setAttribute("aria-pressed", "false");
        selectedProduct = choice;
        selectedProduct.setAttribute("aria-pressed", "true");
        updateProduct();
        productPicker.close();
    } else if (event.target === productPicker) {
        const {left, right, top, bottom} = productPicker.getBoundingClientRect();
        if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) {
            productPicker.close();
        }
    }
});
navigationButton.addEventListener("click", () => {
    navigation.showModal();
    navigationButton.setAttribute("aria-expanded", "true");
});
navigation.addEventListener("close", () => {
    navigationButton.setAttribute("aria-expanded", "false");
});
navigation.addEventListener("click", event => {
    if (event.target === navigation && event.clientX >= navigation.getBoundingClientRect().right) {
        navigation.close();
    }
});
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
updateProduct();
previewSelectedFile();

// Выключаем камеру при уходе со страницы
window.addEventListener("pagehide", stopCamera);
window.addEventListener("pageshow", event => {
    if (event.persisted) startCamera();
});
