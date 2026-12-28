# Reference

## `confiq`

Primary application API: loading, explanation, specs, built-in sources, source protocols, handles, and exceptions.

```{eval-rst}
.. automodule:: confiq
   :members:
```

## `confiq.source`

Built-in sources are re-exported from `confiq`. Advanced CLI and alias-source protocols live in `confiq.source`:

```{eval-rst}
.. automodule:: confiq.source
   :members: AliasedSource, BindingSource, CommandContext, RawBinding
```

## `confiq.plugins`

Plugin hookspecs, `hookimpl`, adapter protocol, and pipeline type aliases for custom extensions:

```{eval-rst}
.. automodule:: confiq.plugins
   :members:
```

## `confiq.adapter`

Built-in schema adapters (`SchemaAdapter` is documented under `confiq.plugins`):

```{eval-rst}
.. automodule:: confiq.adapter
   :members: DataclassAdapter, PydanticAdapter, SchemalessAdapter, TypedDictAdapter
```

## `confiq.loader`

Format loaders and extension-to-loader registry:

```{eval-rst}
.. automodule:: confiq.loader
   :members:
```

## `confiq.exceptions`

All exception classes and `ErrorContext` live in `confiq.exceptions` and are re-exported from `confiq`.

```{eval-rst}
.. automodule:: confiq.exceptions
   :members:
   :no-index:
```
