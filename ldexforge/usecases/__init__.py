"""Use-case plugins.  The engine (model, xmlio, student, gates, forge) never names an element;
everything specific to one exchange lives in a plugin named by usecase.xml's `plugin=`:

    load_reader(path)                 -> reader object (optional; default: spec.Reader)
    map_event(uc, reader, ev)         -> the reference record (accept or reject root)
    reject_reason(uc, reader, ev)     -> reason code or None
    conformance(uc, reader, record)   -> problems: reader scope and minimum necessary
    allowed_phi_tokens(uc, reader, ev)-> tokens from PHI-classed fields this reader may receive
    corpus / seed_corpus / variants   -> synthetic events
    planted(uc, reader)               -> (event, good record, [(name, broken record)]) for F7
    leak_probe(uc)                    -> (test id, path, source field) for F8b
    reader_summary(uc, reader)        -> lines for an LLM prompt
"""
