from pydantic import BaseModel, ConfigDict, Field


class AddArguments(BaseModel):
    # strict: "5" is not an integer. Without it Pydantic would quietly convert it.
    model_config = ConfigDict(strict=True)

    a: int = Field(description="First number")
    b: int = Field(description="Second number")


def tool_add(args: AddArguments) -> str:
    return str(args.a + args.b)
