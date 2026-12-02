/* Service Worker каталога Duty Free.
   Кэширует приложение целиком (включая фото) при первой установке —
   дальше каталог работает офлайн.
   Обновления: data.js, catalog.enc и index.html берутся из сети, когда сеть есть
   (офлайн — из кэша). Поэтому после замены файлов на хостинге
   достаточно один раз открыть каталог при интернете. */
const VERSION = 'dfc-v2';

const SHELL = [
  './',
  './index.html',
  './data.js',
  './catalog.enc',
  './manifest.webmanifest',
  './icons/icon-192.png',
  './icons/icon-512.png',
  './icons/maskable-512.png',
  './icons/apple-touch-icon.png',
  './img/absolut-1l.jpg',
  './img/bacardi-1l.jpg',
  './img/baileys-1l.jpg',
  './img/bombay-1l.jpg',
  './img/chivas-12-07.jpg',
  './img/cuervo-silver-07.jpg',
  './img/glenfiddich-12-07.jpg',
  './img/grey-goose-1l.jpg',
  './img/havana-7-07.jpg',
  './img/hennessy-vs-07.jpg',
  './img/jack-daniels-07.jpg',
  './img/jacobs-creek-shiraz.jpg',
  './img/johnnie-walker-black-07.jpg',
  './img/marlboro-carton.jpg',
  './img/martini-bianco-1l.jpg',
  './img/moet-brut-075.jpg',
  './img/patron-silver-07.jpg',
  './img/remy-vsop-07.jpg',
  './img/tanqueray-07.jpg',
  './img/veuve-yl-075.jpg',
];

self.addEventListener('install', e => {
  e.waitUntil((async () => {
    const cache = await caches.open(VERSION);
    // каждый файл отдельно: один сбой не должен ломать офлайн целиком
    await Promise.all(SHELL.map(u => cache.add(u).catch(() => {})));
  })());
});

self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(k => k !== VERSION).map(k => caches.delete(k)));
    await self.clients.claim();
  })());
});

async function cacheFirst(req){
  const cache = await caches.open(VERSION);
  const hit = await cache.match(req);
  if (hit) return hit;
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch(e){
    return hit || Response.error();
  }
}

async function networkFirst(req){
  const cache = await caches.open(VERSION);
  try {
    const res = await fetch(req);
    if (res.ok) cache.put(req, res.clone());
    return res;
  } catch(e){
    const hit = await cache.match(req);
    if (hit) return hit;
    if (req.mode === 'navigate'){
      const shell = await cache.match('./index.html') || await cache.match('./');
      if (shell) return shell;
    }
    return Response.error();
  }
}

async function swr(req){
  const cache = await caches.open(VERSION);
  const hit = await cache.match(req);
  const net = fetch(req).then(res => { if (res.ok) cache.put(req, res.clone()); return res; }).catch(() => null);
  return hit || (await net) || Response.error();
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  let url;
  try { url = new URL(req.url); } catch(err){ return; }
  if (url.origin !== self.location.origin) return; // внешние фото не перехватываем
  const isImg  = url.pathname.includes('/img/') || req.destination === 'image';
  const isData = url.pathname.endsWith('/data.js') || url.pathname.endsWith('/catalog.enc');
  const isNav  = req.mode === 'navigate' || url.pathname.endsWith('/index.html') || url.pathname === '/' || url.pathname.endsWith('/');
  if (isImg) e.respondWith(cacheFirst(req));
  else if (isData || isNav) e.respondWith(networkFirst(req));
  else e.respondWith(swr(req));
});
