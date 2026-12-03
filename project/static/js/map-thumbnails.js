import * as pdfjsLib from 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/4.3.136/pdf.min.mjs';

pdfjsLib.GlobalWorkerOptions.workerSrc = 'https://cdnjs.cloudflare.com/ajax/libs/pdf.js/4.3.136/pdf.worker.min.mjs';

async function renderThumbnail(container) {
    const canvas = container.querySelector('canvas');
    const message = container.querySelector('span');

    try {
        const loadingTask = pdfjsLib.getDocument(container.dataset.pdfUrl);
        const pdf = await loadingTask.promise;
        const page = await pdf.getPage(1);
        const baseViewport = page.getViewport({ scale: 1 });
        const scale = Math.min(640 / baseViewport.width, 360 / baseViewport.height);
        const viewport = page.getViewport({ scale });
        canvas.width = Math.ceil(viewport.width);
        canvas.height = Math.ceil(viewport.height);
        await page.render({ canvasContext: canvas.getContext('2d'), viewport }).promise;
        container.classList.add('loaded');
        message.remove();
        page.cleanup();
        await pdf.destroy();
    } catch (error) {
        message.textContent = 'Preview unavailable';
        console.error('Unable to render map thumbnail:', error);
    }
}

const thumbnails = document.querySelectorAll('.map-thumbnail[data-pdf-url]');
const observer = new IntersectionObserver(entries => {
    entries.forEach(entry => {
        if (!entry.isIntersecting) return;
        observer.unobserve(entry.target);
        renderThumbnail(entry.target);
    });
}, { rootMargin: '160px' });

thumbnails.forEach(thumbnail => observer.observe(thumbnail));