"""Constantes da integração DOU."""

from homeassistant.const import Platform

DOMAIN = "dou_alerta"
PLATFORMS = [Platform.BUTTON, Platform.DATE, Platform.SENSOR, Platform.TEXT]

CONF_EMAIL = "email"
CONF_SENHA = "senha"
CONF_NOMES = "nomes"
CONF_ORGAO = "orgao"
CONF_NOTIFICAR = "notificar"
CONF_INTERVALO = "intervalo_horas"
INTERVALO_PADRAO = 2

ATTR_NOME = "nome"
ATTR_DATA_INICIO = "data_inicio"
ATTR_DATA_FIM = "data_fim"

SERVICO_BUSCAR = "buscar"
EVENTO_NOVA = "dou_alerta_nova_publicacao"

DIAS_RECENTES = 7
# Limite para recuperar edições depois de um tempo desligado.
DIAS_RECUPERACAO = 30
# O INLABS guarda as edições dos últimos 4 meses.
DIAS_DISPONIVEIS = 120
