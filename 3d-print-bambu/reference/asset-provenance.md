# Происхождение внешних моделей и референсов

В корне проекта заведи `assets.json`. Один внешний файл - одна запись. В `external_roots` перечисли папки с входными ассетами. Без списка проверяются существующие `references`, `external` и `assets/incoming`. Передай каждый внешний файл вне этих папок через `--external`. Сверка охватывает указанные папки и файлы проекта.

```json
{
  "external_roots": ["references"],
  "assets": [{
    "file": "references/model.glb",
    "source_url": "https://example.org/model",
    "author": "Имя автора",
    "license": "CC-BY-4.0",
    "attribution_required": true,
    "derivatives_allowed": true,
    "commercial_print_allowed": true,
    "retrieved_at": "2026-11-29",
    "sha256": "<SHA-256 файла>",
    "license_review": {
      "confirmed": true,
      "reviewed_by": "Имя проверившего",
      "checked_at": "2026-11-29",
      "license_url": "https://creativecommons.org/licenses/by/4.0/"
    }
  }]
}
```

В примере замени значения по источнику. Хэш в PowerShell - `(Get-FileHash -LiteralPath 'references/model.glb' -Algorithm SHA256).Hash.ToLowerInvariant()`.

    python -X utf8 "$baseRoot/scripts/asset_manifest.py" assets.json --use personal
    python -X utf8 "$baseRoot/scripts/asset_manifest.py" assets.json --use derive
    python -X utf8 "$baseRoot/scripts/asset_manifest.py" assets.json --use commercial-derive --external "incoming/part.stl"

Режим `commercial` относится к использованию оригинала, `commercial-derive` одновременно проверяет коммерческую выдачу и переработку. Перед выдачей проверь лицензию в источнике и запиши результат в `license_review`. Поддерживаются SPDX-идентификаторы CC 3.0/4.0, CC0 и перечисленные в коде лицензии с уведомлениями. Для других условий укажи `LicenseRef-...` и поясни их в `license_review.notes`. Для ShareAlike укажи `output_license` у переработанного материала, для MIT/BSD/Apache подтверди сохранение уведомлений полем `notices_included`.

При неизвестной лицензии запиши `unknown`, неподтверждённые разрешения обозначь `null`. Скрипт выдаёт обязательства и атрибуцию, которые нужно перенести в результат. Лицензия навыка распространяется на его код. Проверка файла и заявленных условий выполняется локально.

Источники: [SPDX](https://spdx.org/licenses/), [Creative Commons NC/ND](https://creativecommons.org/licenses/by-nc-nd/4.0/) и [ShareAlike](https://creativecommons.org/licenses/by-sa/4.0/).
