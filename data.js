// ============================================================
//  ДАННЫЕ КАТАЛОГА DUTY FREE
//  Этот файл — «база» каталога. Приложение загружает его при
//  каждом запуске (при наличии интернета берёт свежую версию).
//
//  Как обновлять:
//   1) Через чат-ассистента: присылаете фото витрин, получаете
//      update-proposal.json и импортируете его в приложении
//      («Ещё» → «Импорт предложения»), проверяете diff и применяете.
//   2) Вручную: правите/добавляете позиции прямо в приложении,
//      затем «Ещё» → «Экспорт data.js» и заменяете этот файл на хостинге.
//
//  Формат позиции:
//   id       — уникальный латинский идентификатор (не меняйте у существующих)
//   name     — название (показывается в каталоге и в сообщении для Telegram)
//   category — один из id из списка CATEGORIES ниже
//   volume   — объём/фасовка (строка, можно по-русски)
//   country  — страна (необязательно)
//   price    — цена в ЕВРО (число)
//   img      — путь к фото: 'img/<id>.jpg', внешняя ссылка https://...
//              или data-URI (встроенное фото из галереи)
//  Новые категории добавляйте в CATEGORIES — фильтр подхватит сам.
// ============================================================

const CATEGORIES = [
  { id: 'whiskey',  name: 'Виски' },
  { id: 'vodka',    name: 'Водка' },
  { id: 'rum',      name: 'Ром' },
  { id: 'gin',      name: 'Джин' },
  { id: 'tequila',  name: 'Текила' },
  { id: 'cognac',   name: 'Коньяк и бренди' },
  { id: 'sparkling',name: 'Игристое' },
  { id: 'wine',     name: 'Вино' },
  { id: 'vermouth', name: 'Вермут и аперитив' },
  { id: 'liqueur',  name: 'Ликёр' },
  { id: 'beer',     name: 'Пиво' },
  { id: 'tobacco',  name: 'Табак' },
  { id: 'perfume',  name: 'Парфюмерия' },
  { id: 'cosmetics',name: 'Косметика' },
  { id: 'other',    name: 'Другое' },
];

// ВАЖНО: цены ниже — ДЕМО (правдоподобные ориентиры duty free, €).
// Замените их реальными после распознавания ваших фото витрин.
const PRODUCTS = [
  { id: 'jack-daniels-07',       name: "Jack Daniel's Tennessee Whiskey",   category: 'whiskey',   volume: '0.7 л',  country: 'США',        price: 31.50, img: 'img/jack-daniels-07.jpg' },
  { id: 'johnnie-walker-black-07', name: 'Johnnie Walker Black Label',      category: 'whiskey',   volume: '0.7 л',  country: 'Шотландия',  price: 33.90, img: 'img/johnnie-walker-black-07.jpg' },
  { id: 'chivas-12-07',          name: 'Chivas Regal 12 лет',               category: 'whiskey',   volume: '0.7 л',  country: 'Шотландия',  price: 30.50, img: 'img/chivas-12-07.jpg' },
  { id: 'glenfiddich-12-07',     name: 'Glenfiddich 12 лет',                category: 'whiskey',   volume: '0.7 л',  country: 'Шотландия',  price: 39.90, img: 'img/glenfiddich-12-07.jpg' },
  { id: 'absolut-1l',            name: 'Absolut Vodka',                     category: 'vodka',     volume: '1 л',    country: 'Швеция',     price: 15.90, img: 'img/absolut-1l.jpg' },
  { id: 'grey-goose-1l',         name: 'Grey Goose',                        category: 'vodka',     volume: '1 л',    country: 'Франция',    price: 32.90, img: 'img/grey-goose-1l.jpg' },
  { id: 'bacardi-1l',            name: 'Bacardi Carta Blanca',              category: 'rum',       volume: '1 л',    country: 'Пуэрто-Рико', price: 16.90, img: 'img/bacardi-1l.jpg' },
  { id: 'havana-7-07',           name: 'Havana Club Añejo 7 Años',          category: 'rum',       volume: '0.7 л',  country: 'Куба',       price: 22.50, img: 'img/havana-7-07.jpg' },
  { id: 'bombay-1l',             name: 'Bombay Sapphire',                   category: 'gin',       volume: '1 л',    country: 'Англия',     price: 21.90, img: 'img/bombay-1l.jpg' },
  { id: 'tanqueray-07',          name: 'Tanqueray London Dry',              category: 'gin',       volume: '0.7 л',  country: 'Англия',     price: 19.90, img: 'img/tanqueray-07.jpg' },
  { id: 'cuervo-silver-07',      name: 'José Cuervo Especial Silver',       category: 'tequila',   volume: '0.7 л',  country: 'Мексика',    price: 23.50, img: 'img/cuervo-silver-07.jpg' },
  { id: 'patron-silver-07',      name: 'Patrón Silver',                     category: 'tequila',   volume: '0.7 л',  country: 'Мексика',    price: 54.90, img: 'img/patron-silver-07.jpg' },
  { id: 'hennessy-vs-07',        name: 'Hennessy V.S',                      category: 'cognac',    volume: '0.7 л',  country: 'Франция',    price: 42.90, img: 'img/hennessy-vs-07.jpg' },
  { id: 'remy-vsop-07',          name: 'Rémy Martin VSOP',                  category: 'cognac',    volume: '0.7 л',  country: 'Франция',    price: 46.50, img: 'img/remy-vsop-07.jpg' },
  { id: 'moet-brut-075',         name: 'Moët & Chandon Brut Impérial',      category: 'sparkling', volume: '0.75 л', country: 'Франция',    price: 47.50, img: 'img/moet-brut-075.jpg' },
  { id: 'veuve-yl-075',          name: 'Veuve Clicquot Yellow Label',       category: 'sparkling', volume: '0.75 л', country: 'Франция',    price: 52.90, img: 'img/veuve-yl-075.jpg' },
  { id: 'martini-bianco-1l',     name: 'Martini Bianco',                    category: 'vermouth',  volume: '1 л',    country: 'Италия',     price: 12.50, img: 'img/martini-bianco-1l.jpg' },
  { id: 'baileys-1l',            name: 'Baileys Original',                  category: 'liqueur',   volume: '1 л',    country: 'Ирландия',   price: 19.90, img: 'img/baileys-1l.jpg' },
  { id: 'marlboro-carton',       name: 'Marlboro Red (блок)',               category: 'tobacco',   volume: '200 шт', country: 'США',        price: 42.00, img: 'img/marlboro-carton.jpg' },
  { id: 'jacobs-creek-shiraz',   name: "Jacob's Creek Shiraz Cabernet",     category: 'wine',      volume: '0.75 л', country: 'Австралия',  price: 11.50, img: 'img/jacobs-creek-shiraz.jpg' },
];
