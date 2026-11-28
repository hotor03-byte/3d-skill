import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'

const USAGE = `Модель Three.js (фабрика img2threejs: .ts или .js) -> двоичный STL для печати.

  node threejs_to_stl.mjs --factory src/createObjectModel.ts --out STL/model.stl --height-mm 120

  --factory    файл с функцией, которая возвращает THREE.Object3D
  --out        путь к выходному STL
  --export     имя функции (по умолчанию: default, иначе первая функция create*)
  --height-mm  высота модели в мм (приоритет над --scale)
  --scale      множитель единиц сцены в мм (по умолчанию 1)
  --keep-y-up  сохранить ориентацию (по умолчанию ось Y Three.js становится осью Z печати)
  -h, --help   показать справку

Низ модели ставится на z = 0, модель центрируется по X/Y. Все сетки сцены
с учётом вложенных преобразований и InstancedMesh сливаются в один STL.
Пакет tsx нужен рядом с конвертером, three должен быть доступен из папки фабрики.`

function positiveNumber(value, key) {
  const number = Number(value)
  if (!Number.isFinite(number) || number <= 0) {
    throw new Error(`${key}: ожидается конечное число больше нуля`)
  }
  return number
}

function parseArgs(argv) {
  const args = { export: null, heightMm: null, scale: 1, yUp: true }
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i]
    const val = () => {
      if (i + 1 >= argv.length) throw new Error(`нет значения для ${key}`)
      return argv[++i]
    }
    if (key === '-h' || key === '--help') return { help: true }
    if (key === '--factory') args.factory = path.resolve(val())
    else if (key === '--out') args.out = path.resolve(val())
    else if (key === '--export') args.export = val()
    else if (key === '--height-mm') args.heightMm = positiveNumber(val(), key)
    else if (key === '--scale') args.scale = positiveNumber(val(), key)
    else if (key === '--keep-y-up') args.yUp = false
    else throw new Error(`неизвестный параметр ${key}`)
  }
  if (!args.factory || !args.out) throw new Error('нужны --factory и --out')
  return args
}

function pickFactory(mod, name) {
  // При импорте CommonJS его module.exports находится в namespace.default.
  const namespaces = [mod, mod.default]
  const key = name ?? 'default'
  for (const exports of namespaces) {
    if (exports != null && Object.hasOwn(exports, key) && typeof exports[key] === 'function') return exports[key]
  }
  if (name) throw new Error(`в модуле нет функции ${name}`)
  for (const exports of namespaces) {
    const create = Object.keys(exports ?? {}).find((k) => /^create/i.test(k) && typeof exports[k] === 'function')
    if (create) return exports[create]
  }
  throw new Error('не найдена функция-фабрика: укажите --export')
}

async function loadModel(factory, name) {
  const [{ tsImport }, { register }] = await Promise.all([import('tsx/esm/api'), import('tsx/cjs/api')])
  // На новых Node tsImport сам ставит только ESM-загрузчик. CommonJS может содержать TypeScript.
  const unregister = register()
  try {
    const mod = await tsImport(pathToFileURL(factory).href, import.meta.url)
    return await pickFactory(mod, name)()
  } finally {
    unregister()
  }
}

// Собирает треугольники всех сеток в мировых координатах.
function collectTriangles(root) {
  root.updateMatrixWorld(true)
  const tris = []
  root.traverse((obj) => {
    if (!obj.isMesh || !obj.geometry?.attributes?.position || obj.visible === false) return
    const pos = obj.geometry.attributes.position
    const index = obj.geometry.index
    const count = index ? index.count : pos.count
    const matrices = []
    if (obj.isInstancedMesh) {
      const inst = new obj.matrixWorld.constructor()
      for (let k = 0; k < obj.count; k++) {
        obj.getMatrixAt(k, inst)
        matrices.push(obj.matrixWorld.clone().multiply(inst))
      }
    } else {
      matrices.push(obj.matrixWorld)
    }
    for (const m of matrices) {
      const e = m.elements
      const mirrored = m.determinant() < 0
      const at = (i) => {
        const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i)
        return [
          e[0] * x + e[4] * y + e[8] * z + e[12],
          e[1] * x + e[5] * y + e[9] * z + e[13],
          e[2] * x + e[6] * y + e[10] * z + e[14],
        ]
      }
      for (let t = 0; t + 2 < count; t += 3) {
        const [a, b, c] = index ? [index.getX(t), index.getX(t + 1), index.getX(t + 2)] : [t, t + 1, t + 2]
        tris.push(mirrored ? [at(a), at(c), at(b)] : [at(a), at(b), at(c)])
      }
    }
  })
  return tris
}

function normalize(tris, { yUp, heightMm, scale }) {
  if (tris.length === 0) throw new Error('в сцене нет треугольников')
  const pts = tris.flat()
  if (yUp) for (const p of pts) { const [x, y, z] = p; p[0] = x; p[1] = -z; p[2] = y }
  const lo = [Infinity, Infinity, Infinity], hi = [-Infinity, -Infinity, -Infinity]
  for (const p of pts) for (let k = 0; k < 3; k++) { lo[k] = Math.min(lo[k], p[k]); hi[k] = Math.max(hi[k], p[k]) }
  const height = hi[2] - lo[2]
  const s = heightMm === null ? scale : heightMm / height
  if (!Number.isFinite(s) || s <= 0) throw new Error('масштаб не определён (высота модели 0?)')
  const cx = (lo[0] + hi[0]) / 2, cy = (lo[1] + hi[1]) / 2
  // Каждая вершина — отдельный массив, поэтому преобразуем на месте один раз.
  for (const p of pts) { p[0] = (p[0] - cx) * s; p[1] = (p[1] - cy) * s; p[2] = (p[2] - lo[2]) * s }
  return { scale: s, size: [0, 1, 2].map((k) => (hi[k] - lo[k]) * s) }
}

function writeBinaryStl(tris, file) {
  const buf = Buffer.alloc(84 + tris.length * 50)
  buf.write('img2threejs -> STL (3d-print-bambu)', 0, 'ascii')
  buf.writeUInt32LE(tris.length, 80)
  let o = 84
  for (const [a, b, c] of tris) {
    const u = [b[0] - a[0], b[1] - a[1], b[2] - a[2]]
    const v = [c[0] - a[0], c[1] - a[1], c[2] - a[2]]
    const n = [u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]]
    const len = Math.hypot(...n) || 1
    for (const x of [...n.map((q) => q / len), ...a, ...b, ...c]) { buf.writeFloatLE(x, o); o += 4 }
    o += 2
  }
  fs.mkdirSync(path.dirname(file), { recursive: true })
  fs.writeFileSync(file, buf)
}

async function main() {
  const args = parseArgs(process.argv.slice(2))
  if (args.help) {
    console.log(USAGE)
    return
  }
  const root = await loadModel(args.factory, args.export)
  if (!root?.isObject3D) throw new Error('фабрика вернула не THREE.Object3D')
  const tris = collectTriangles(root)
  const { scale, size } = normalize(tris, args)
  writeBinaryStl(tris, args.out)
  console.log(JSON.stringify({ out: args.out, triangles: tris.length, scale_to_mm: scale,
    size_mm: size.map((x) => Math.round(x * 100) / 100) }))
}

main().catch((err) => {
  console.error(`ошибка: ${err.message}`)
  process.exit(1)
})
