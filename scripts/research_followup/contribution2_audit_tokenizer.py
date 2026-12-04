"""Read the frozen fast-tokenizer JSON without Transformers version conversion."""
import json
from pathlib import Path


class FrozenFastTokenizer:
    def __init__(self, directory):
        from tokenizers import Tokenizer
        path=Path(directory)/'tokenizer.json'
        spec=json.loads(path.read_text(encoding='utf-8'))
        self.backend=Tokenizer.from_file(str(path))
        self.all_special_ids=[item['id'] for item in spec['added_tokens'] if item['special']]

    def decode(self, ids, *, skip_special_tokens=True, clean_up_tokenization_spaces=False):
        if clean_up_tokenization_spaces:
            raise ValueError('Offset audit requires unmodified decoded text')
        return self.backend.decode(ids,skip_special_tokens=skip_special_tokens)

    def __call__(self, text, *, add_special_tokens=False, return_offsets_mapping=True):
        encoded=self.backend.encode(text,add_special_tokens=add_special_tokens)
        return dict(input_ids=encoded.ids,offset_mapping=encoded.offsets)
