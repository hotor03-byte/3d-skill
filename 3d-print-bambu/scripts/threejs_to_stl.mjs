// Модель Three.js (фабрика img2threejs: .ts или .js) -> двоичный STL для печати.
//
//   node threejs_to_stl.mjs --factory src/createObjectModel.ts --out STL/model.stl --height-mm 120
//
// --factory   файл, экспортирующий функцию, которая возвращает THREE.Object3D
// --export    имя функции (по умолчанию: default, иначе первая функция create*)
// --height-mm масштаб так, чтобы высота модели стала N мм (иначе --scale, по умолчанию 1)
// --scale     множитель единиц сцены в мм (например 1000, если сцена в метрах)
// --keep-y-up не поворачивать: по умолчанию ось Y Three.js становится осью Z печати
//
// Модель ставится на стол (низ z = 0) и центрируется по X/Y. Все сетки сцены
// (с учётом вложенных преобразований и InstancedMesh) сливаются в один STL.
// Пакет three должен быть доступен из папки фабрики (npm i three в проекте модели).
import fs from 'node:fs'
import path from 'node:path'
import { pathToFileURL } from 'node:url'
import { tsImport } from 'tsx/esm/api'

function parseArgs(argv) {
  const args = { export: null, heightMm: null, scale: 1, yUp: true }
  for (let i = 0; i < argv.length; i++) {
    const key = argv[i]
    const val = () => {
      if (i + 1 >= argv.length) throw new Error(`нет значения для ${key}`)
      return argv[++i]
    }
    if (key === '--factory') args.factory = path.resolve(val())
    else if (key === '--out') args.out = path.resolve(val())
    else if (key === '--export') args.export = val()
    else if (key === '--height-mm') args.heightMm = Number(val())
    else if (key === '--scale') args.scale = Number(val())
    else if (key === '--keep-y-up') args.yUp = false
    else throw new Error(`неизвестный параметр ${key}`)
  }
  if (!args.factory || !args.out) throw new Error('нужны --factory и --out')
  return args
}

function pickFactory(mod, name) {
  if (name) {
    if (typeof mod[name] !== 'function') throw new Error(`в модуле нет функции ${name}`)
    return mod[name]
  }
  if (typeof mod.default === 'function') return mod.default
  const key = Object.keys(mod).find((k) => /^create/i.test(k) && typeof mod[k] === 'function')
  if (!key) throw new Error('не найдена функция-фабрика: укажите --export')
  return mod[key]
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
      const at = (i) => {
        const x = pos.getX(i), y = pos.getY(i), z = pos.getZ(i)
        return [
          e[0] * x + e[4] * y + e[8] * z + e[12],
          e[1] * x + e[5] * y + e[9] * z + e[13],
          e[2] * x + e[6] * y + e[10] * z + e[14],
        ]
      }
      for (let t = 0; t + 2 < count; t += 3) {
        const ids = index ? [index.getX(t), index.getX(t + 1), index.getX(t + 2)] : [t, t + 1, t + 2]
        tris.push(ids.map(at))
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
  const s = heightMm ? heightMm / height : scale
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
  const mod = await tsImport(pathToFileURL(args.factory).href, import.meta.url)
  const root = await pickFactory(mod, args.export)()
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
