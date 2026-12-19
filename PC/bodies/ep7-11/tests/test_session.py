import struct, test_controls, synthetic, verify_osd
class Session(test_controls.Controls):
    def test_status_then_snap(self):
        self.cmd('status')
        cam=synthetic.Mock()
        request=self.cam.request
        def simulate(line):
            if not line.startswith('X '):return request(line)
            i,g,o,n=map(int,line.split()[1:])
            if i==17:raise RuntimeError('ERROR selector 17 is not provided by this camera build')  # no photo records yet
            if i==16:data=struct.pack('<32I',*([0x324c5045,g,7,0x10108]+[0]*28))  # the session block: connected, picture running
            else:data=bytes(4) if (i,o,n)==(15,0,4) else cam(0x94bc,(0x314c5045,0x53430000+i,g,o,n))  # Simulate idle picker status.
            response='PIX '+data.hex()
            with (self.cam.folder/'raw.log').open('ab')as log:
                log.write(('mock > '+line+'\n'+response+'\nOK\n').encode())
            return [response]
        self.cam.request=simulate
        self.cmd('status')
        self.cmd('snap')
        log=self.cam.folder/'raw.log'
        raw=log.read_bytes()
        self.assertIn(b' > X 1 ',raw)  # U5: the screen is read at once on any connected, non-blocked screen (no picker pre-read)
        self.assertNotIn(b' > X 17 ',raw)  # no photo records needed
        self.assertTrue(verify_osd.verify(self.cam.folder,self.w[1])['pixel_match'])
        log.write_bytes(raw.replace(b' > X 1 ',b' > X 2 ',1))
        with self.assertRaisesRegex(ValueError,'opening DC'):
            verify_osd.verify(self.cam.folder,self.w[1])
