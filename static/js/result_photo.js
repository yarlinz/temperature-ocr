const photoViewer = document.getElementById("measurementPhotoViewer");
const photoImage = document.getElementById("measurementPhotoImage");
const photoStatus = document.getElementById("measurementPhotoStatus");

document.addEventListener("click", event => {
    const photoLink = event.target.closest("a[data-measurement-photo]");
    if (!photoLink || typeof photoViewer.showModal !== "function" ||
        event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) {
        return;
    }
    event.preventDefault();
    photoViewer.showModal();
    if (photoImage.getAttribute("src") !== photoLink.href) {
        photoImage.hidden = true;
        photoStatus.hidden = false;
        photoStatus.textContent = "Загружаем фотографию…";
        photoImage.src = photoLink.href;
    }
});

photoImage.addEventListener("load", () => {
    photoImage.hidden = false;
    photoStatus.hidden = true;
});

photoImage.addEventListener("error", () => {
    photoImage.removeAttribute("src");
    photoStatus.textContent = "Не удалось загрузить фотографию.";
    photoStatus.hidden = false;
});

photoViewer.addEventListener("click", event => {
    if (event.target !== photoViewer) return;
    const {left, right, top, bottom} = photoViewer.getBoundingClientRect();
    if (event.clientX < left || event.clientX > right || event.clientY < top || event.clientY > bottom) {
        photoViewer.close();
    }
});
