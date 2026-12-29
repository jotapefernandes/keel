# Keel

App de macOS que baixa os materiais do seu Moodle para pastas numeradas, organizadas por semestre, avisa o que é novo e guarda as versões antigas e novas. Não é um produto oficial do Moodle nem de nenhuma escola.

*macOS app that downloads your Moodle course files into numbered folders by semester, tells you what is new and keeps old and new versions. Unofficial. Interface in Portuguese and English.*

## Instalar / Install

macOS 14 ou mais novo. Cole no Terminal / paste into Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/jotapefernandes/keel/main/install.sh | bash
```

Se faltarem as Command Line Tools da Apple, o instalador abre a janela delas; depois rode o comando de novo. O app é compilado no seu Mac e instalado em `~/Applications`.

## Usar / Use
1. Informe o endereço do seu Moodle e clique em **Entrar no Moodle**; o login acontece numa janela do sistema. O Moodle precisa ter o serviço de aplicativo móvel ativado.
2. Marque as disciplinas em **Minhas disciplinas** e baixe.
3. **Outras disciplinas** vem desligada. Ligada, ela procura disciplinas abertas a visitantes sem senha, o que gera muitos pedidos ao servidor da sua escola: confira as regras de uso antes.

## Atualizações / Updates
O app procura uma versão nova ao abrir e a cada 6 horas, compila no seu Mac e reabre. Dá para desligar em **Ajustes**. Atenção: atualizar sozinho significa executar o código que estiver publicado neste repositório.

## Privacidade / Privacy
O app só lê o Moodle. A senha é digitada no navegador; o token de acesso fica no Keychain do Mac. Nada é enviado a outro servidor, exceto a consulta de atualização ao GitHub.

## Testes / Tests
```bash
/usr/bin/python3 -m unittest
```

## Versões assinadas / Signed releases
A partir da 1.2.0 o app só se atualiza para versões assinadas com a chave em `release_signers`.

## Licença / License
[MIT](LICENSE)
