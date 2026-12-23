"""Retrieval-augmented report writing (Phase 3): library search, the frozen prompt and the checks.

Ayesha Tariq built the RAG package in ml/rag (PR #19). Its shared code lives here (D163), so the
app and her scripts use one copy of the search, the prompt and the checks; the scripts in ml/rag
import it and stay runnable for reproducibility.
"""
