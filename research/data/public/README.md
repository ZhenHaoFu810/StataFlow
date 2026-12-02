# 验证用公开数据

本目录保存 Stata 与 Python 对照使用的固定输入。面板、工具变量、计数与 DID 等数据的来源、文件位置和历史用途见[数据登记表](../../../docs/validation/dataset-registry.md)。`ships.csv` 和 `medpar.csv` 的 Stata 来源及校验值见 [PPML 数据说明](ppmlhdfe/README.md)。FF3、FF5 文件保留了 Eugene F. Fama 和 Kenneth R. French 的原始版权声明。第三方数据的引用和再分发须遵循各自来源的说明。

## 重建 JTRAIN 和 EZUNEM

普通测试直接读取已提交的数据。需要复核准备过程时，在仓库根目录安装数据脚本的可选依赖，并将结果写入单独的目录。

```bash
python -m pip install wooldridge
python research/data/public/did/prepare_jtrain.py --output-dir rebuilt-data
python research/data/public/did/prepare_ezunem.py --output-dir rebuilt-data
```

| 文件 | 行数 | 代表从未处理的 `first_treat` 值 |
|---|---:|---:|
| `jtrain_prepared.dta` | 471 | 0 |
| `ezunem_prepared.dta` | 198 | 0 |
| `ezunem_prepared_didimp.dta` | 198 | -1 |

这些值是上述数据文件的存储编码。在 `did_imputation` 中用缺失值代表从未处理，有限数值会被解释为真实的首次处理期。例如，读取 JTRAIN 后执行 `df["first_treat"] = df["first_treat"].replace(0, float("nan"))`。读取 EZUNEM 的历史 `didimp` 文件时，转换表中的 `-1`。[带逐行样本断言的 JTRAIN 示例](../../../tests/test_did_imputation_covariance.py)
