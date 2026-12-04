from lark import Lark, Transformer, Tree

# Define a simple LTL grammar (can be extended as needed)
ltl_grammar = r'''
    ?start: expr
    ?expr: expr "->" expr   -> implies
         | expr "<->" expr  -> iff
         | expr "&" expr    -> and_
         | expr "|" expr    -> or_
         | "!" expr         -> not_
         | "~" expr         -> not_
         | "¬" expr         -> not_
         | "(" expr ")"
         | ATOM
    ATOM: /[a-zA-Z_][a-zA-Z0-9_]*/
    %ignore " "
'''

parser = Lark(ltl_grammar, start='start')

class ImplicationExtractor(Transformer):
    def __init__(self):
        self.pairs = []
    def implies(self, items):
        # items[0] is precondition, items[1] is action
        pre = items[0]
        act = items[1]
        self.pairs.append((self._to_str(pre), self._to_str(act)))
        return Tree('implies', items)
    def iff(self, items):
        # Biconditional: treat as two implications
        left = items[0]
        right = items[1]
        self.pairs.append((self._to_str(left), self._to_str(right)))
        self.pairs.append((self._to_str(right), self._to_str(left)))
        return Tree('iff', items)
    def _to_str(self, tree):
        if isinstance(tree, Tree):
            if tree.data == "and_":
                return f"({self._to_str(tree.children[0])} & {self._to_str(tree.children[1])})"
            if tree.data == "or_":
                return f"({self._to_str(tree.children[0])} | {self._to_str(tree.children[1])})"
            if tree.data == "implies":
                return f"({self._to_str(tree.children[0])} -> {self._to_str(tree.children[1])})"
            if tree.data == "iff":
                return f"({self._to_str(tree.children[0])} <-> {self._to_str(tree.children[1])})"
            if tree.data == "not_":
                return f"!{self._to_str(tree.children[0])}"
            return "(" + " ".join(self._to_str(child) for child in tree.children) + ")"
        else:
            return str(tree)

def extract_all_precondition_action_pairs_lark(formula):
    tree = parser.parse(formula)
    extractor = ImplicationExtractor()
    extractor.transform(tree)
    return extractor.pairs

# Example usage:
if __name__ == "__main__":
    test = "(A -> B) & (C <-> D) & (!E -> F)"
    pairs = extract_all_precondition_action_pairs_lark(test)
    print("Extracted pairs:", pairs)
