__all__ = ['ContextualModules']

from collections.abc import Callable
from contextvars import ContextVar
from functools import wraps
from importlib import import_module
from inspect import Parameter, signature
from keyword import iskeyword
from types import ModuleType
from typing import Any, Optional, Self
from warnings import warn


class ContextualModules:
    class Builder:
        def __init__(self):
            self.modules: dict[str, ModuleType | ImportError] = {}
            self.ctx_class: Optional[type[ContextualModules.Context]] = None

        def add_module(self, module_path: str, name: Optional[str] = None) -> Self:
            key: str = module_path.strip('.').replace('.', '_') if name is None else name
            if iskeyword(key) or not key.isidentifier():
                raise ValueError(f"'{key}' can not be a keyword and must be an identifier!")
            elif key in self.modules:
                raise ValueError(f"'{key}' is already taken!")
            try:
                module = import_module(module_path)
            except ImportError as error:
                warn(f"Failed to import '{module_path}' as '{key}' with error:\n-> {error} <-")
                self.modules[key] = error
            else:
                self.modules[key] = module
            return self

        def set_context(self, ctx_class: type[ContextualModules.Context]) -> Self:
            if not issubclass(ctx_class, ContextualModules.Context):
                raise ValueError(f"'ctx_class' must be a subclass of ContextualModules.Context!")
            self.ctx_class = ctx_class
            return self

        def build(self) -> ContextualModules:
            modules: dict[str, ModuleType] = {
                key: value for key, value in self.modules.items() if isinstance(value, ModuleType)
            }

            if not modules:
                raise ImportError(f'At least one module must import successfully using .add_module(...)!')
            return ContextualModules(modules, ctx_class=self.ctx_class)

    class Context:
        def __init__(self, manager: ContextualModules, module: ModuleType, *args, **kwargs):
            self._manager = manager
            self._module = module
            if args or kwargs:
                raise ValueError('Unexpected (keyword) arguments!')

        def __getattr__(self, name: str) -> Any:
            return getattr(self._module, name)

        def __enter__(self) -> Self:
            self._manager._append(self)
            return self

        async def __aenter__(self) -> Self:
            return self.__enter__()

        def __exit__(self, exc_type, exc_val, exc_tb):
            self._manager._pop(self)

        async def __aexit__(self, exc_type, exc_val, exc_tb):
            self.__exit__(exc_type, exc_val, exc_tb)

    def __init__(self, modules: dict[str, ModuleType], ctx_class: Optional[type[ContextualModules.Context]] = None):
        if not modules:
            raise ValueError('At least one module is required!')
        self._modules = dict(modules)
        self._default = next(iter(self._modules.values()))
        self._ctx_class = ContextualModules.Context if ctx_class is None else ctx_class
        if not issubclass(self._ctx_class, ContextualModules.Context):
            raise TypeError(f"'ctx_class' must be a subclass of ContextualModules.Context!")
        # noinspection bad-assignment
        self._stack: ContextVar[tuple[ContextualModules.Context, ...]] = (
            ContextVar(f'ContextualModules._stack.{id(self)}', default=())
        )

    def __getattr__(self, key: str) -> Any:
        if key not in self._modules:
            raise AttributeError(f"'{key}' does not reference a successfully imported module!")
        return self._modules[key]

    def _append(self, ctx: Context):
        self._stack.set(self._stack.get() + (ctx,))

    def _pop(self, ctx: Context):
        stack = self._stack.get()
        if not stack or stack[-1] is not ctx:
            raise RuntimeError("Can not pop this context as it is not the most recent!")
        self._stack.set(stack[:-1])

    def context(self, key: Optional[str] = None, *args, **kwargs) -> Context:
        if key is None:
            return self._ctx_class(self, self._default, *args, **kwargs)
        elif key in self._modules:
            return self._ctx_class(self, self._modules[key], *args, **kwargs)
        else:
            raise KeyError(f"'{key}' does not reference a successfully imported module!")

    def contextify(self, func: Callable) -> Callable:
        ctx_params = signature(func).parameters.get('ctx')
        if ctx_params is None or ctx_params.kind is not Parameter.KEYWORD_ONLY:
            raise TypeError(f"The function must declare 'ctx' as keyword-only!")

        @wraps(func)
        def wrapper(*args, ctx: Optional[ContextualModules.Context] = None, **kwargs):
            if ctx is None:
                stack = self._stack.get()
                ctx = stack[-1] if stack else self.context()
            return func(*args, ctx=ctx, **kwargs)
        return wrapper