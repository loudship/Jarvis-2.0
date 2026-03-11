import ast
from dataclasses import dataclass


@dataclass
class SecurityGauntlet:
    banned_modules: tuple = (
        "os",
        "subprocess",
        "socket",
        "requests",
        "urllib",
        "shutil",
        "pathlib",
    )
    banned_calls: tuple = (
        ("os", "system"),
        ("os", "popen"),
        ("subprocess", "Popen"),
        ("subprocess", "run"),
        ("subprocess", "call"),
        ("__import__", None),
        ("eval", None),
        ("exec", None),
    )

    def is_safe(self, code: str) -> bool:
        try:
            tree = ast.parse(code)
        except SyntaxError:
            return False

        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = node.names if isinstance(node, ast.Import) else [ast.alias(name=node.module or "")]
                for alias in names:
                    root = (alias.name or "").split(".")[0]
                    if root in self.banned_modules:
                        return False

            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    for fn_name, _ in self.banned_calls:
                        if node.func.id == fn_name:
                            return False

                if isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name):
                    call_pair = (node.func.value.id, node.func.attr)
                    if call_pair in self.banned_calls:
                        return False

        return True


gauntlet = SecurityGauntlet()
