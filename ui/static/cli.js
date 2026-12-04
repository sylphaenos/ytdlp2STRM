let run_block = false;
document.addEventListener('DOMContentLoaded', function() {

    const terminal = document.getElementById('terminal');
    let statusReceived = false;
    
    function showTerminalContent(message) {
        const skeleton = document.getElementById('cli-skeleton');
        const cliContent = terminal.querySelector('pre');
        const codeElement = terminal.querySelector('code');
        if(skeleton) {
            skeleton.classList.add('hidden');
        }
        if(cliContent) {
            cliContent.classList.remove('hidden');
        }
        if(message && codeElement) {
            codeElement.textContent += message + '\n';
        }
    }
    
    if(typeof io === 'undefined') {
        showTerminalContent('Socket.IO is not available. The web console cannot load.');
        return;
    }
    
    const socket = io.connect(location.protocol + '//' + document.domain + ':' + location.port);

    terminal.addEventListener('click', function() {
        const input = document.querySelector('#terminal .input-line input');
        if(input) {
            input.focus({ preventScroll: true });
        }
    });

    document.querySelectorAll('.play-btn').forEach(function(button) {
      button.addEventListener('click', function() {
        if(!run_block){
          const mediaName = this.getAttribute('data-media-name');
          const command = `python cli.py --media ${mediaName} --params direct`;
          
          // Remove the input before running
          const existingInput = document.querySelector('#terminal .input-line');
          if(existingInput) {
            existingInput.remove();
          }
          
          // Scroll to the CLI
          const cliSection = document.getElementById('terminal');
          if(cliSection) {
            cliSection.scrollIntoView({ behavior: 'smooth', block: 'start' });
          }
          
          // Send the command
          addLine(command, true);
          socket.emit('execute_command', command);
        }else{
          alert('Wait for the current run to finish.');
        }
      });
    });

    function scrollToBottom() {
        terminal.scrollTop = terminal.scrollHeight;
    }

    function addLine(text, isCommand=false) {
        const codeElement = terminal.querySelector('code');
        if(isCommand) {
            codeElement.textContent += '$ ' + text + '\n';
        } else {
            codeElement.textContent += text + '\n';
        }

        scrollToBottom();
    }
    
    // The input line where you type a command
    function handleCommandInput() {
        const codeElement = terminal.querySelector('code');
        const inputLine = document.createElement('div');
        inputLine.className = 'input-line flex items-center gap-2';
        inputLine.style.cssText = 'margin-top: 8px;';
        const prompt = document.createElement('span');
        prompt.textContent = '$ ';
        prompt.style.cssText = 'color: #9ca3af;';
        const input = document.createElement('input');
        input.type = 'text';
        input.style.cssText = 'background: transparent; border: none; outline: none; color: #d1d5db; flex: 1; font-family: monospace; font-size: 0.875rem;';
        inputLine.appendChild(prompt);
        inputLine.appendChild(input);
        terminal.appendChild(inputLine);
        
        // Focus without scrolling
        input.focus({ preventScroll: true });
        
        input.addEventListener('keydown', function(event) {
            if(event.key === 'Enter' && input.value.trim() !== '') {
                const command = input.value.trim();
                addLine(command, true); // Show the command in the terminal
                socket.emit('execute_command', command);
                inputLine.remove();
            }
        });
    }

    socket.on('connect_error', function() {
        showTerminalContent('Could not connect to the server. Check that ytdlp2STRM is running.');
    });

    socket.on('execution_status', function(data) {
        statusReceived = true;
        // Hide the placeholder, show the real content
        showTerminalContent();
        
        // Sync the run state with the server
        run_block = data.is_running;
        
        // Create the input only when nothing is running
        if(!run_block) {
            // Remove the old input
            const existingInput = document.querySelector('#terminal .input-line');
            if(existingInput) {
                existingInput.remove();
            }
            handleCommandInput();
        }
        
        // Scroll to the end after loading the history
        setTimeout(scrollToBottom, 100);
    });

    setTimeout(function() {
        if(!statusReceived) {
            showTerminalContent('The web console state was not received.');
        }
    }, 5000);

    socket.on('execution_started', function() {
        // A run is in progress
        run_block = true;
        // Remove the input
        const existingInput = document.querySelector('#terminal .input-line');
        if(existingInput) {
            existingInput.remove();
        }
    });

    socket.on('command_output', function(msg) {
        addLine(msg, false);
    });
    
    // A command has finished
    socket.on('command_completed', function() {
        run_block = false;
        // Remove the old input before creating a new one
        const existingInput = document.querySelector('#terminal .input-line');
        if(existingInput) {
            existingInput.remove();
        }
        handleCommandInput(); // Create the input again, ready for the next command
        
        // Scroll to the end
        setTimeout(scrollToBottom, 50);
    });
});
