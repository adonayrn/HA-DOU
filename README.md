![Logo do DOU](custom_components/dou_alerta/brand/icon.png)

# DOU (Diário Oficial da União) para o Home Assistant

Avisa quando um nome aparece no DOU e permite buscar um nome em um período.

A logo aparece a partir do Home Assistant 2026.3. Em versões anteriores, a integração funciona sem ela.

As edições vêm do [INLABS](https://inlabs.in.gov.br/), serviço gratuito da Imprensa Nacional que [permite download automático](https://github.com/Imprensa-Nacional/inlabs). É preciso ter uma conta lá.

## Instalação

1. Crie a conta em <https://inlabs.in.gov.br/>.
2. Instale por um destes caminhos:
   - **HACS:** no menu de três pontos, abra **Repositórios personalizados**, adicione `https://github.com/adonayrn/HA-DOU` com o tipo **Integração** e baixe **DOU**.
   - **Manual:** copie a pasta `custom_components/dou_alerta` para dentro de `config/custom_components/` do Home Assistant. No Filebrowser e em alguns outros complementos, a pasta `config` aparece como `homeassistant`.
3. Reinicie o Home Assistant. O recarregamento rápido não basta.
4. Em **Configurações > Dispositivos e serviços > Adicionar integração**, procure por **DOU**.
5. Informe a conta do INLABS, os nomes e, se quiser, o celular que recebe o aviso.

Para mudar os nomes depois, use o menu da integração e escolha **Reconfigurar**.

O e-mail e a senha ficam guardados na configuração do Home Assistant, sem criptografia, como nas outras integrações. Use uma senha exclusiva.

## Como funciona

- Verifica a cada 2 horas (ajustável) as seções 1, 2 e 3 e as edições extras.
- Maiúsculas e acentos não fazem diferença. O nome precisa aparecer inteiro.
- Na instalação, lê os últimos 7 dias e avisa só o que saiu no dia. O resto aparece no sensor.
- Se o Home Assistant ficar desligado, recupera até 30 dias.
- Cada publicação encontrada traz o próprio dia, seção, página e link do Diário Oficial. Se não houver link, traz o número da edição.
- A página é aquela em que a matéria começa. Em matérias longas, o nome pode estar em uma página seguinte.
- Algumas edições extras trazem só uma imagem, sem texto. Elas não podem ser pesquisadas e ficam registradas no log.
- Homônimos geram avisos. O campo **Órgão** ajuda a filtrar, mas vale para todos os nomes e também para a busca rápida do painel.
- Entrar no site do INLABS com a mesma conta pode encerrar a sessão da integração, e vice-versa. Ela entra de novo sozinha.

## Busca rápida por período

No dispositivo **DOU**, preencha o nome, a data inicial e a final, e aperte **Buscar no período**. O resultado chega como notificação no Home Assistant e fica no sensor **Resultado da busca rápida**.

O INLABS guarda os últimos 4 meses. A busca baixa todas as edições do período, então períodos longos demoram.

Cartão para o painel (confira os nomes das entidades na sua instalação: se o dispositivo estiver em uma área, eles começam com o nome dela, como `sensor.escritorio_dou_...`):

```yaml
type: vertical-stack
cards:
  - type: entities
    title: Busca no DOU
    entities:
      - text.dou_busca_rapida_nome
      - date.dou_busca_rapida_de
      - date.dou_busca_rapida_ate
      - button.dou_buscar_no_periodo
      - sensor.dou_resultado_da_busca_rapida
  - type: markdown
    content: >-
      {% set s = 'sensor.dou_resultado_da_busca_rapida' %}
      {% if state_attr(s, 'buscando') %}Buscando...{% else %}
      {% for p in state_attr(s, 'publicacoes') or [] %}

      - {{ p.data }}, {{ p.secao }}, página {{ p.pagina or "não informada" }}: {% if p.link %}[{{ p.titulo }}]({{ p.link }}){% else %}{{ p.titulo }} (Diário Oficial nº {{ p.edicao }}){% endif %}
      {% endfor %}{% endif %}
```

A mesma busca existe como ação, para scripts: `dou_alerta.buscar`, com `nome`, `data_inicio`, `data_fim` e `orgao`.

## Automações

Cada publicação nova dispara o evento `dou_alerta_nova_publicacao`, com `nome`, `titulo`, `data`, `secao`, `orgao`, `tipo`, `trecho`, `link`, `pagina` e `edicao` (número do Diário Oficial).
