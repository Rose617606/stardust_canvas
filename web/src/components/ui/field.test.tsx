/** H6：`field.tsx` 是 shadcn 官方 field 的**裁剪版**（删了 Separator/Error/
 *  horizontal 档，加了本仓的 group/vertical/`data-slot`）。这里只钉改过的契约，
 *  不重测 Radix Label，也不测间距/字号等纯样式。 */

import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";

import {
  Field,
  FieldContent,
  FieldDescription,
  FieldGroup,
  FieldLabel,
  FieldLegend,
  FieldSet,
} from "./field";

afterEach(cleanup);

describe("Field（裁剪版）项目自定契约", () => {
  it("FieldSet/FieldLegend 保持 fieldset/legend 语义与 data-slot", () => {
    const { container } = render(
      <FieldSet>
        <FieldLegend>分组</FieldLegend>
      </FieldSet>,
    );
    const set = container.querySelector('[data-slot="field-set"]');
    const legend = container.querySelector('[data-slot="field-legend"]');
    expect(set?.tagName).toBe("FIELDSET");
    expect(legend?.tagName).toBe("LEGEND");
    expect(legend).toHaveAttribute("data-variant", "legend");
    expect(legend?.textContent).toBe("分组");
  });

  it("Field 是 group＋vertical；Group/Content/Description 的 data-slot 都在", () => {
    const { container } = render(
      <FieldGroup>
        <Field>
          <FieldContent>
            <FieldDescription>说明</FieldDescription>
          </FieldContent>
        </Field>
      </FieldGroup>,
    );
    const field = container.querySelector('[data-slot="field"]') as HTMLElement;
    expect(field.getAttribute("role")).toBe("group");
    expect(field.getAttribute("data-orientation")).toBe("vertical");
    expect(container.querySelector('[data-slot="field-group"]')).not.toBeNull();
    expect(container.querySelector('[data-slot="field-content"]')).not.toBeNull();
    expect(container.querySelector('[data-slot="field-description"]')?.tagName).toBe("P");
  });

  it("FieldLabel 的 htmlFor 真连到控件（可访问名走 Label）", () => {
    render(
      <Field>
        <FieldLabel htmlFor="field-name">名称</FieldLabel>
        <input id="field-name" />
      </Field>,
    );
    const label = screen.getByText("名称");
    expect(label.tagName).toBe("LABEL");
    expect(label.getAttribute("for")).toBe("field-name");
    expect(screen.getByLabelText("名称").id).toBe("field-name");
  });
});
