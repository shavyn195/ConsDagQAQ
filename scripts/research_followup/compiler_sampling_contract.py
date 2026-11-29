"""Require the intended untruncated sampling law before an on-policy update."""
from transformers import GenerationConfig

SAMPLING_OVERRIDES=dict(temperature=1.0,top_p=1.0,top_k=0,use_model_defaults=False)


def checked_generation(model,tok,cfg):
    requested=GenerationConfig(do_sample=True,temperature=1.,top_p=1.,top_k=0,
        max_new_tokens=cfg['max_new_tokens'],num_return_sequences=cfg['samples_per_prompt'],
        pad_token_id=tok.pad_token_id,eos_token_id=tok.eos_token_id,repetition_penalty=1.)
    effective,_=model._prepare_generation_config(requested,**SAMPLING_OVERRIDES)
    expected=dict(do_sample=True,temperature=1.,top_p=1.,top_k=0,repetition_penalty=1.,
        num_beams=1,no_repeat_ngram_size=0,renormalize_logits=False,
        bad_words_ids=None,force_words_ids=None,suppress_tokens=None,begin_suppress_tokens=None,
        forced_bos_token_id=None,forced_eos_token_id=None,watermarking_config=None)
    for name,value in expected.items():
        assert getattr(effective,name,None)==value,(name,getattr(effective,name,None),value)
    return requested,effective.to_dict()
