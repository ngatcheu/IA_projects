"""Taille des sections en tokens du modèle d'embedding (troncature au-delà du maximum)."""

import statistics

from commun import embedder, load_passages

MAX_TOKENS = 512  # e5-large ; 128 pour MiniLM


def main() -> None:
    tokenizer = embedder().model.tokenizer   # le tokenizer exact du modèle
    tokenizer.no_truncation()   # fastembed le règle pour tronquer à 512 : on ne verrait rien
    tokenizer.no_padding()
    passages = load_passages()
    sizes = [(len(tokenizer.encode(f"passage: {p.text}").ids), p) for p in passages]
    counts = [n for n, _ in sizes]
    print(f"{len(counts)} sections : min {min(counts)}, médiane "
          f"{statistics.median(counts):.0f}, max {max(counts)} tokens")
    for n, p in sorted(sizes, key=lambda s: s[0], reverse=True)[:5]:
        print(f"  {n:>4}  {p.source} — {p.section}")
    over = [p for n, p in sizes if n > MAX_TOKENS]
    print(f"{len(over)} section(s) au-delà de {MAX_TOKENS} tokens (tronquées)")


if __name__ == "__main__":
    main()
