#!/usr/bin/env python3
"""SmartFlow Pipeline v4 — Modular TRT-based extraction.

Replaces the monolithic extract_final.main() with a modular pipeline:

  PDF -> pdftotext -> CapaExtractor -> Router -> TRT Extractor -> results.json -> Supabase

Usage:
  python3 pipeline.py                          # incremental (new files only)
  python3 pipeline.py --all                    # reprocess everything
  python3 pipeline.py --file Processo_XXXXX    # reprocess specific file
  python3 pipeline.py --perito "Dr. Silva"     # filter by expert name
  python3 pipeline.py --no-supabase            # skip Supabase checks (offline)
  python3 pipeline.py --no-upload              # extract only, skip Supabase upload

Backward-compatible with extract_final.py — produces the same results.json
format that create_supabase.py expects.
"""

import os
import sys
import json
import argparse
import time
import traceback
from multiprocessing import Pool, cpu_count
from pathlib import Path

# ---------------------------------------------------------------------------
# Path setup — must happen before any local imports
# ---------------------------------------------------------------------------
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)
sys.path.insert(0, os.path.join(SCRIPT_DIR, '..', 'database'))

from capa_extractor import CapaExtractor
from router import Router
from trt import TRTRegistry

# Ensure TRT2 is registered (imported for side-effect)
from trt import trt2  # noqa: F401


# ---------------------------------------------------------------------------
# Module-level globals for multiprocessing (Pool.map requires picklable func)
# ---------------------------------------------------------------------------
_PERITO_GLOBAL = ''
_NO_SUPABASE_GLOBAL = False


# =========================================================================
# Single-file processing
# =========================================================================

def process_single(txt_path: str, perito_name: str = '',
                   router: Router = None) -> dict:
    """Process a single TXT file through the modular pipeline.

    Steps:
      1. Read text from file
      2. Extract CAPA (first page) for process number + TRT region
      3. Route: TRT detection + new/update check via Supabase
      4. Run TRT-specific extractor (delegates to extract_final.process_file)
      5. Merge routing metadata into result dict

    Args:
        txt_path:    Full path to the .txt file.
        perito_name: Expert name for filtering in multi-expert processes.
        router:      Shared Router instance (avoids re-creating per file).

    Returns:
        Flat dict in the same format as extract_final.process_file().
    """
    with open(txt_path, 'r', encoding='utf-8', errors='ignore') as f:
        full_text = f.read()

    base_name = Path(txt_path).stem

    # -- Step 1: CAPA extraction -------------------------------------------
    capa = CapaExtractor()
    first_page = CapaExtractor.extract_first_page(full_text)
    capa_result = capa.extract(first_page)

    print(f'  CAPA: {capa_result.numero_processo} | {capa_result.regiao_trt}')

    # -- Step 2: Route -----------------------------------------------------
    if router is None:
        router = Router(use_supabase=True)

    try:
        decision = router.route(capa_result)
        print(f'  ROUTE: {decision.mode} | {decision.trt_code} '
              f'| extractor={decision.extractor_class.__name__}')
    except (ValueError, LookupError) as exc:
        # Fallback: if routing fails (bad process number, unknown TRT),
        # use the default TRT2 extractor
        print(f'  ROUTE: FALLBACK (error: {exc})')
        from trt.trt2 import TRT2Extractor
        decision = None

        class _FallbackDecision:
            mode = 'new'
            trt_code = 'TRT2'
            extractor_class = TRT2Extractor
            existing_id = None
            existing_data = None

        decision = _FallbackDecision()

    # -- Step 3: Check for incremental extraction --------------------------
    skip_ids = set()
    if decision.mode == 'update' and decision.existing_data:
        # Retrieve doc_ids already processed from Supabase metadata
        meta_raw = decision.existing_data.get('metadata')
        if meta_raw:
            import json as _json
            try:
                meta = _json.loads(meta_raw) if isinstance(meta_raw, str) else meta_raw
                prev_ids = meta.get('doc_ids_processados', [])
                if prev_ids:
                    skip_ids = set(prev_ids)
                    print(f'  INCREMENTAL: {len(skip_ids)} docs já processados, extraindo apenas novos')
            except (ValueError, TypeError):
                pass

    # -- Step 4: Extract with TRT-specific extractor -----------------------
    extractor = decision.extractor_class()
    result = extractor.process(base_name, perito_name)

    # -- Step 5: Merge routing info into result ----------------------------
    result.data['_routing'] = {
        'mode': decision.mode,
        'trt_code': decision.trt_code,
        'existing_id': decision.existing_id,
    }
    if skip_ids:
        result.data['_incremental_skip_count'] = len(skip_ids)

    return result.data


# =========================================================================
# Safe wrapper for multiprocessing
# =========================================================================

def _safe_process_single(name: str) -> dict:
    """Wrapper with error handling for Pool.map().

    Uses module-level globals _PERITO_GLOBAL and _NO_SUPABASE_GLOBAL
    since Pool.map cannot pass extra arguments.
    """
    try:
        txt_dir = _resolve_txt_dir()
        txt_path = os.path.join(txt_dir, f'{name}.txt')

        # Each worker creates its own Router (Supabase connections
        # are not fork-safe)
        router = Router(use_supabase=not _NO_SUPABASE_GLOBAL)
        return process_single(txt_path, perito_name=_PERITO_GLOBAL,
                              router=router)
    except Exception as e:
        print(f'  ERRO em {name}: {e}', flush=True)
        traceback.print_exc()
        return None


# =========================================================================
# Directory resolution
# =========================================================================

def _resolve_txt_dir(txt_dir: str = None) -> str:
    """Resolve the TXT directory, matching extract_final.py logic."""
    if txt_dir and os.path.isdir(txt_dir):
        return txt_dir
    if os.path.isdir('Dados/txt') and os.listdir('Dados/txt'):
        return 'Dados/txt'
    if os.path.isdir('Dados/txt_first'):
        return 'Dados/txt_first'
    raise FileNotFoundError(
        'Nenhum diretorio Dados/txt/ ou txt_first/ encontrado.')


# =========================================================================
# Main pipeline
# =========================================================================

def main():
    parser = argparse.ArgumentParser(
        description='SmartFlow Pipeline v4 — Modular TRT-based extraction',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 pipeline.py                        # incremental
  python3 pipeline.py --all                  # reprocess all
  python3 pipeline.py --file Processo_XXXXX  # single file
  python3 pipeline.py --perito "Dr. Silva"   # filter by expert
  python3 pipeline.py --no-supabase          # offline mode
  python3 pipeline.py --no-upload            # skip Supabase upload
        """,
    )
    parser.add_argument(
        '--dir', default=None,
        help='Directory with TXT files (default: Dados/txt)')
    parser.add_argument(
        '--file',
        help='Reprocess file(s) matching this substring')
    parser.add_argument(
        '--perito', default='',
        help='Expert name filter')
    parser.add_argument(
        '--output', default='Dados/json/results.json',
        help='Output JSON path (default: Dados/json/results.json)')
    parser.add_argument(
        '--all', action='store_true',
        help='Force reprocessing of all files')
    parser.add_argument(
        '--no-supabase', action='store_true',
        help='Skip Supabase routing check (always route as new)')
    parser.add_argument(
        '--no-upload', action='store_true',
        help='Skip Supabase upload after extraction')
    parser.add_argument(
        '--workers', type=int, default=0,
        help='Number of parallel workers (default: auto, max 6)')
    args = parser.parse_args()

    print('========================================')
    print(' SmartFlow Pipeline v4 — Modular        ')
    print(f' Perito: {args.perito or "(nenhum)"}')
    print('========================================')
    print()

    # -- Resolve TXT directory ---------------------------------------------
    try:
        txt_dir = _resolve_txt_dir(args.dir)
    except FileNotFoundError as e:
        print(f'ERRO: {e}')
        return []

    all_names = sorted([
        f[:-4] for f in os.listdir(txt_dir) if f.endswith('.txt')
    ])

    if not all_names:
        print(f'Nenhum arquivo .txt encontrado em {txt_dir}/')
        return []

    # -- Load existing results (incremental) -------------------------------
    existing: dict = {}
    if os.path.exists(args.output):
        try:
            with open(args.output, encoding='utf-8') as f:
                for r in json.load(f):
                    existing[r['Arquivo']] = r
        except (json.JSONDecodeError, KeyError):
            print(f'AVISO: {args.output} corrompido, reprocessando tudo.')
            existing = {}

    # -- Determine which files to process ----------------------------------
    if args.file:
        names_to_process = [n for n in all_names if args.file in n]
        print(f'Reprocessando arquivo(s) com "{args.file}": '
              f'{len(names_to_process)} encontrado(s)')
    elif args.all:
        names_to_process = all_names
        print(f'Reprocessando TODOS os {len(all_names)} arquivos (--all)...')
    else:
        names_to_process = [n for n in all_names if n not in existing]
        skipped = len(all_names) - len(names_to_process)
        if skipped:
            print(f'Incremental: {skipped} arquivo(s) ja processado(s), '
                  f'pulando.')
        if not names_to_process:
            print('Nenhum arquivo novo para processar.')
            return list(existing.values())
        print(f'Processando {len(names_to_process)} arquivo(s) novo(s) '
              f'de {txt_dir}/...')

    if not names_to_process:
        print('Nenhum arquivo encontrado para processar.')
        return list(existing.values())

    # -- Configure globals for multiprocessing -----------------------------
    global _PERITO_GLOBAL, _NO_SUPABASE_GLOBAL
    _PERITO_GLOBAL = args.perito
    _NO_SUPABASE_GLOBAL = args.no_supabase

    # -- Parallel processing -----------------------------------------------
    t0 = time.time()
    workers = args.workers if args.workers > 0 else min(cpu_count(), 6)

    if len(names_to_process) == 1 or workers == 1:
        # Sequential mode
        new_results = []
        for name in names_to_process:
            print(f'\n[{len(new_results)+1}/{len(names_to_process)}] {name}')
            data = _safe_process_single(name)
            if data:
                new_results.append(data)
                missing = data.get('campos_faltando', [])
                if missing:
                    print(f'    FALTANDO: {", ".join(missing)}')
    else:
        print(f'\nUsando {workers} workers paralelos...')
        with Pool(workers) as pool:
            raw = pool.map(_safe_process_single, names_to_process)
        new_results = [r for r in raw if r is not None]

        # Print summary for parallel results
        for data in new_results:
            name = data.get('Arquivo', '')
            missing = data.get('campos_faltando', [])
            if missing:
                print(f'  {name[:55]}\n    FALTANDO: {", ".join(missing)}')

    elapsed = time.time() - t0
    count = max(len(new_results), 1)
    print(f'\n  -> {len(new_results)} processado(s) em {elapsed:.1f}s '
          f'({elapsed/count:.2f}s/arquivo)')

    # -- Merge new results with existing -----------------------------------
    existing.update({r['Arquivo']: r for r in new_results})
    # Maintain order (sorted by name)
    results = [existing[n] for n in all_names if n in existing]

    # -- Write results.json ------------------------------------------------
    output_dir = os.path.dirname(args.output)
    if output_dir:
        os.makedirs(output_dir, exist_ok=True)

    with open(args.output, 'w', encoding='utf-8') as f:
        json.dump(results, f, ensure_ascii=False, indent=2)
    print(f'\nSalvo: {len(results)} registros totais -> {args.output}')

    # -- Supabase upload (optional) ----------------------------------------
    if not args.no_upload:
        print('\n[Supabase] Gravando no Supabase...')
        try:
            import create_supabase
            create_supabase.main()
        except Exception as e:
            print(f'  ERRO Supabase: {e}')
            traceback.print_exc()
    else:
        print('\n[Supabase] Upload ignorado (--no-upload).')

    return results


if __name__ == '__main__':
    main()
