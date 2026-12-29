"""Constrain action syntax only; never choose a transformation or certify code."""


def response_format(*, hypothesis_done, available, tools_left, checks_left, listed):
    def object_schema(action, fields=None):
        properties = {"action": {"const": action}}
        properties.update(fields or {})
        return {
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }

    string = {"type": "string", "minLength": 1, "maxLength": 1600}
    if not hypothesis_done:
        schema = object_schema("hypothesis", {"hypothesis": string})
    else:
        options = [object_schema("finish", {"reason": string})]
        if tools_left > 0:
            if not listed:
                options.append(object_schema("list_transformations"))
            if checks_left > 0:
                options.append(
                    object_schema(
                        "generate",
                        {
                            "replacement": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 24000,
                            },
                            "reason": string,
                        },
                    )
                )
                if available:
                    options.append(
                        object_schema(
                            "check_generated",
                            {"proposal_id": {"type": "string", "enum": list(available)}},
                        )
                    )
        schema = options[0] if len(options) == 1 else {"anyOf": options}
    return {"type": "json_object", "schema": schema}
