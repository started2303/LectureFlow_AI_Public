'use strict';
const menu=document.querySelector('.menu-toggle'),nav=document.querySelector('#site-nav');
menu.addEventListener('click',()=>{const opened=menu.getAttribute('aria-expanded')!=='true';menu.setAttribute('aria-expanded',String(opened));nav.classList.toggle('open',opened);});
nav.addEventListener('click',event=>{if(event.target.closest('a')){nav.classList.remove('open');menu.setAttribute('aria-expanded','false');}});
document.addEventListener('keydown',event=>{if(event.key==='Escape'){nav.classList.remove('open');menu.setAttribute('aria-expanded','false');}});
const demoPages = [2, 4, 8];
let demoIndex = 0;
function showDemo(index) {
  demoIndex = (index + demoPages.length) % demoPages.length;
  const preview = document.querySelector('#demo-slide');
  preview.src = '/static/demo-' + (demoIndex + 1) + '.webp';
  preview.alt = window.LF.t('home.demo') + ' · ' + demoPages[demoIndex] + ' / 12';
  document.querySelector('#demo-position').textContent = (demoIndex + 1) + ' / ' + demoPages.length;
}
document.querySelector('#demo-prev').onclick = () => showDemo(demoIndex - 1);
document.querySelector('#demo-next').onclick = () => showDemo(demoIndex + 1);
window.addEventListener('lectureflow:language', () => showDemo(demoIndex));
showDemo(0);
if ('IntersectionObserver' in window) {
  const observer = new IntersectionObserver(entries => entries.forEach(entry => {
    if (entry.isIntersecting) {
      entry.target.classList.add('studio-visible');
      observer.unobserve(entry.target);
    }
  }), {threshold:0.12});
  document.querySelectorAll('.section-heading,.process-grid li,.feature,.saved-demo,.closing-section').forEach(el => observer.observe(el));
  document.querySelectorAll('.process-grid li').forEach((el,i) => el.style.animationDelay = (i * 65) + 'ms');
}
